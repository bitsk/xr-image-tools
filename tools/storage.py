# SPDX-License-Identifier: GPL-3.0-or-later
"""Space budgets and reclamation of registered build intermediates."""
import atexit
import argparse
from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

GIB = 1024 ** 3
DEFAULTS = dict(schema=1, reserve_gib=64, working_gib=32, bulk_root=None,
                require_separate_filesystem=False, root_reserve_gib=0)


def policy_for(output):
    explicit = os.environ.get('XR_STORAGE_POLICY')
    candidates = [Path(explicit)] if explicit else [
        p / '.xr-storage.json' for p in
        [Path(output).resolve(), *Path(output).resolve().parents,
         *Path(__file__).resolve().parents]]
    if not explicit:
        candidates.append(Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) /
                          'xr-image-tools/storage.json')
    policy = dict(DEFAULTS)
    for path in candidates:
        if not path.is_file():
            if explicit:
                raise ValueError('Storage policy does not exist: ' + str(path))
            continue
        data = json.loads(path.read_text())
        if data.get('schema') != 1 or set(data) - set(DEFAULTS):
            raise ValueError('Invalid storage policy: ' + str(path))
        policy.update(data)
        break
    for key in ['reserve_gib', 'working_gib', 'root_reserve_gib']:
        if not isinstance(policy[key], (int, float)) or not math.isfinite(policy[key]) or policy[key] < 0:
            raise ValueError('Invalid storage budget: ' + key)
    return policy


def filesystem(path):
    path = Path(path).resolve()
    while not path.exists():
        path = path.parent
    return path


@contextmanager
def lease(output):
    path = Path(output) / '.xr-build.lock'
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Build output is in use: ' + str(output)) from error
        yield
    finally:
        os.close(fd)


class Guard:
    def __init__(self, output, policy=None):
        self.output = Path(output).resolve()
        self.policy = policy_for(output) if policy is None else {**DEFAULTS, **policy}
        bulk = self.policy['bulk_root']
        if bulk and not self.output.is_relative_to(Path(bulk).resolve()):
            raise ValueError('Place bulk build outputs under the configured bulk_root: ' + str(bulk))
        if self.policy['require_separate_filesystem'] and os.stat(filesystem(self.output)).st_dev == os.stat('/').st_dev:
            raise ValueError('Bulk output filesystem is not mounted separately from the root filesystem')
        self.reserved = int(self.policy['reserve_gib'] * GIB)
        self.receipt = None
        self._lease = None
        self.finished = False

    def check(self, extra=0, initial=False):
        required = self.reserved + extra
        if initial:
            required += int(self.policy['working_gib'] * GIB)
        free = shutil.disk_usage(filesystem(self.output)).free
        if free < required:
            raise ValueError(
                f'Insufficient build space: {free / GIB:.1f} GiB free, '
                f'{required / GIB:.1f} GiB required including the reserve. '
                'Reclaim registered intermediates or choose another output filesystem.')
        root_required = int(self.policy['root_reserve_gib'] * GIB)
        if root_required and shutil.disk_usage('/').free < root_required:
            raise ValueError('Root filesystem is below its configured free-space reserve')

    def acquire(self):
        self.check(initial=True)
        self.output.mkdir(parents=True, exist_ok=True)
        self._lease = lease(self.output)
        self._lease.__enter__()
        atexit.register(self.close)

    def bind(self, receipt):
        self.receipt = Path(receipt)
        self.mark('running')

    def mark(self, state):
        if self.receipt and self.receipt.exists():
            data = json.loads(self.receipt.read_text())
            data['storage'] = dict(schema=1, state=state, updated_at=time.time())
            temporary = self.receipt.with_name(self.receipt.name + '.storage-tmp')
            temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
            temporary.replace(self.receipt)

    def finish(self):
        self.mark('complete')
        self.finished = True

    def close(self):
        if self._lease:
            try:
                if not self.finished:
                    self.mark('failed')
            finally:
                self._lease.__exit__(None, None, None)
                self._lease = None

    def run(self, argv, **options):
        """Monitor only this command's process group, including its compiler children."""
        self.check()
        options.pop('check', None)
        environment = dict(options.get('env', os.environ))
        environment['_XR_STORAGE_SUPERVISED'] = '1'
        options['env'] = environment
        # A nested helper inherits its caller's monitored process group.
        if os.environ.get('_XR_STORAGE_SUPERVISED') == '1':
            result = subprocess.run([str(x) for x in argv], check=True, **options)
            self.check()
            return result
        with subprocess.Popen([str(x) for x in argv], start_new_session=True, **options) as process:
            try:
                while True:
                    try:
                        stdout, stderr = process.communicate(timeout=2)
                        break
                    except subprocess.TimeoutExpired:
                        self.check()
            except BaseException:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.communicate()
                raise
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, argv, stdout, stderr)
            self.check()
            return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)

    def copyfile(self, source, destination):
        self.check(extra=Path(source).stat().st_size)
        with Path(source).open('rb') as src, Path(destination).open('wb') as dst:
            while block := src.read(8 * 1024 * 1024):
                self.check()
                dst.write(block)


def generated_paths(output):
    """Keep sources, packages, logs, manifests, images and unknown directories."""
    output = Path(output)
    paths = [output / name for name in
             ['cargo-target', 'component-build', 'vendor-packages', 'sysroot']]
    paths += list((output / 'kernel').glob('*/build'))
    return [p for p in paths if p.exists() or p.is_symlink()]


def inspect_tree(path, output):
    if path.is_symlink() or not path.resolve().is_relative_to(output.resolve()):
        raise ValueError('Refusing a generated-directory symlink: ' + str(path))
    mounts = []
    mountinfo = Path('/proc/self/mountinfo')
    if mountinfo.exists():
        mounts = [Path(line.split()[4].replace('\\040', ' ')).resolve()
                  for line in mountinfo.read_text().splitlines()]
    if any(p == path.resolve() or p.is_relative_to(path.resolve()) for p in mounts):
        raise ValueError('Refusing a mounted build directory: ' + str(path))
    entries = {}
    for parent, directories, files in os.walk(path, followlinks=False):
        if '.git' in directories or '.git' in files:
            raise ValueError('Refusing a source checkout inside generated output: ' + str(parent))
        for name in files + [n for n in directories if (Path(parent) / n).is_symlink()]:
            p = Path(parent) / name
            st = p.lstat()
            entries[str(p.relative_to(output))] = (st.st_dev, st.st_ino, st.st_size,
                                                  st.st_mtime_ns, st.st_mode, st.st_blocks, st.st_nlink)
    return entries


def reclaim(output, apply=False, older_than_days=7):
    output = Path(output)
    if output.is_symlink():
        raise ValueError('Refusing a symlink build output')
    receipt_path = output / 'build-manifest.json'
    receipt = json.loads(receipt_path.read_text())
    if receipt.get('storage', {}).get('schema') != 1 or 'component_lock_sha256' not in receipt:
        raise ValueError('Output is not registered for intermediate reclamation')
    if (output / '.xr-keep').exists():
        raise ValueError('Build output is pinned with .xr-keep')
    with lease(output):
        updated = receipt['storage']['updated_at']
        if time.time() - updated < older_than_days * 86400:
            return dict(output=str(output), eligible=False, reason='within retention period')
        snapshots = {}
        paths = generated_paths(output)
        for p in paths:
            snapshots[str(p.relative_to(output))] = inspect_tree(p, output)
        inodes = {}
        for entries in snapshots.values():
            for value in entries.values():
                key = value[:2]
                item = inodes.setdefault(key, dict(count=0, blocks=value[5], links=value[6]))
                item['count'] += 1
        allocated = sum(x['blocks'] * 512 for x in inodes.values())
        reclaimable = sum(x['blocks'] * 512 for x in inodes.values() if x['count'] == x['links'])
        if apply:
            # Revalidate the entire preview before the first deletion.
            for name, entries in snapshots.items():
                if inspect_tree(output / name, output) != entries:
                    raise ValueError('Generated output changed while planning reclamation')
            for p in paths:
                shutil.rmtree(p)
            receipt['storage'].update(state='reclaimed', reclaimed_at=time.time())
            receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
        return dict(output=str(output), eligible=True, applied=apply,
                    paths=list(snapshots), allocated_bytes=allocated,
                    reclaimable_file_bytes=reclaimable,
                    preserved=['sources', 'packages', 'logs', 'build-manifest.json', 'images', 'unknown directories'])


def cleanup(output, apply=False, older_than_days=7, scan=False):
    if not math.isfinite(older_than_days) or older_than_days < 0:
        raise ValueError('Retention days must be nonnegative')
    output = Path(output)
    if output.is_symlink():
        raise ValueError('Refusing a symlink output root')
    outputs = [output]
    if scan:
        outputs = [p for p in output.iterdir()
                   if p.is_dir() and not p.is_symlink() and (p / 'build-manifest.json').is_file()]
    results = []
    for path in outputs:
        try:
            results.append(reclaim(path, apply, older_than_days))
        except (ValueError, OSError) as error:
            if not scan:
                raise
            results.append(dict(output=str(path), eligible=False, reason=str(error)))
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['supervise'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--working-gib', type=float)
    separator = sys.argv.index('--') if '--' in sys.argv else len(sys.argv)
    args = parser.parse_args(sys.argv[1:separator])
    argv = sys.argv[separator + 1:]
    if not argv:
        parser.error('Provide a build command after --')
    guard = Guard(args.output)
    if args.working_gib is not None:
        if not math.isfinite(args.working_gib) or args.working_gib < 0:
            parser.error('Working-space budget must be nonnegative and finite')
        guard.policy['working_gib'] = args.working_gib
    guard.check(initial=True)
    guard.run(argv)
