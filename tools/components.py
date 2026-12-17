#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build distribution packages from exact, independently owned Git snapshots."""
import argparse
from email.parser import Parser
import gzip
import fcntl
import time
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import tempfile
import sys
from storage import Guard, cleanup
from package_versions import check_advance, check_binary, check_versions, refresh_versions

from lumen_profiles import distribution_inputs, locked_components, resolve as resolve_profile

ROOT = Path(__file__).resolve().parents[1]
space_guard = None


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda: source.read(4 * 1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    if space_guard and space_guard.receipt == Path(path) and Path(path).exists():
        value['storage'] = read(Path(path)).get('storage', value.get('storage', {}))
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def command(argv, **options):
    if space_guard:
        return space_guard.run(argv, **options)
    return subprocess.run([str(value) for value in argv], check=True, **options)


def package_info(path, versions=None):
    fields = subprocess.check_output(
        ['dpkg-deb', '-f', str(path), 'Package', 'Version', 'Architecture', 'Source'], text=True)
    info = dict(line.split(': ', 1) for line in fields.splitlines())
    if versions:
        check_binary(versions, info.get('Source', info['Package']).split()[0], info['Version'])
    return dict(package=info['Package'], version=info['Version'],
                architecture=info['Architecture'], file=path.name,
                sha256=digest(path), bytes=path.stat().st_size)


def audit_project_headers(repo, sources, prefix, lock, required=()):
    """Verify compiler-read XR contracts, including their actual paths."""
    expected = {}
    for owner, entry in lock['components'].items():
        for path, checksum in entry.get('public_headers_sha256', {}).items():
            if path.startswith('include/xr/'):
                expected[path.removeprefix('include/')] = (owner, checksum)
    observed = {}
    for depfile in repo.rglob('*.o.d'):
        for token in shlex.split(depfile.read_text().replace('\\\n', ' ')):
            if not token.startswith('/') or '/include/xr/' not in token:
                continue
            path = Path(token).resolve()
            if not (path.is_relative_to(prefix.resolve()) or path.is_relative_to(sources.resolve())):
                raise ValueError('Compiler consumed XR headers outside this locked build: ' + str(path))
            contract = 'xr/' + str(path).rsplit('/include/xr/', 1)[1]
            checksum = digest(path)
            owner, wanted = expected.get(contract, (None, None))
            if wanted is not None and checksum != wanted:
                raise ValueError('Compiler-read XR contract differs from source lock: ' + contract)
            observed[contract] = dict(path=str(path.relative_to(sources.parent)),
                                      sha256=checksum, owner=owner)
    if set(required) - observed.keys():
        raise ValueError('Missing compiler dependency evidence for XR contracts: ' +
                         ', '.join(sorted(set(required) - observed.keys())))
    return observed


def clean_output(out, days, apply):
    receipt_file = out / 'build-manifest.json'
    receipt = read(receipt_file)
    if days < 0 or not receipt.get('components') or not receipt.get('recipes_sha256'):
        raise ValueError('Expected a component build manifest and a nonnegative age')
    if (out / '.xr-keep').exists() or time.time() - receipt_file.stat().st_mtime < days * 86400:
        return
    sources = out / 'sources'
    for name in ('sources', 'sysroot', 'component-build', 'cargo-target', 'cmake', 'vendor-packages', 'logs'):
        path = out / name
        if not path.is_dir() or path.is_symlink() or any(path.rglob('.xr-keep')):
            continue
        if name != 'sources' and any(path.rglob('.git')):
            continue
        if name == 'sources':
            dirty = False
            for repo in sources.iterdir():
                if not (repo / '.git').exists():
                    continue
                head = subprocess.check_output(['git', '-C', repo, 'rev-parse', 'HEAD'], text=True).strip()
                state = subprocess.check_output(['git', '-C', repo, 'status', '--porcelain'], text=True)
                if head != receipt['components'].get(repo.name, {}).get('commit') or state:
                    dirty = True
                    break
            if dirty:
                print('Keeping sources with local changes')
                continue
        print(('Removing ' if apply else 'Would remove ') + name)
        if apply:
            shutil.rmtree(path)


def main():
    global space_guard
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['plan', 'checkout', 'build', 'index', 'cleanup', 'versions'])
    parser.add_argument('--profile', default='vr-hands')
    parser.add_argument('--architecture', choices=['amd64', 'arm64', 'riscv64'])
    parser.add_argument('--output', type=Path)
    parser.add_argument('--update', action='store_true',
                        help='versions: update the release record after bumping all affected packages')
    parser.add_argument('--source-cache', type=Path,
                        help='Optional canonical Git object cache; dirty files are never read')
    parser.add_argument('--environment', type=Path,
                        help='Explicit toolchain/sysroot/cache configuration; never a source overlay')
    parser.add_argument('--only', action='append', default=[])
    parser.add_argument('--builder-commit', help='Exact builder source commit when running an installed tool')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--keep-going', action='store_true', help='Collect independent package build failures')
    parser.add_argument('--series', choices=('alpha', 'lumen'),
                        help='Select distribution inputs for a shared profile name')
    parser.add_argument('--apply', action='store_true', help='cleanup: execute the previewed reclamation')
    parser.add_argument('--scan', action='store_true', help='cleanup: inspect registered immediate child outputs')
    parser.add_argument('--older-than-days', type=float, help='cleanup: minimum idle retention in days')
    args = parser.parse_args()
    if args.command == 'versions':
        if not args.source_cache or args.series == 'alpha':
            parser.error('versions requires a Lumen --source-cache')
        path = ROOT / 'components.lock.json'
        lock = read(path)
        recipes = read(ROOT / 'build-recipes.json')
        charter = args.source_cache / 'openkylin-xr-1.0-lumen'
        if (charter / '.git').exists():
            project = json.loads(subprocess.check_output(['git', '-C', charter, 'show', 'HEAD:ROADMAP.json']))
            name, version = project['project'].rsplit(' ', 1)
            expected = dict(name=name, version=version, codename='{zh}（{en}）'.format(**project['codename']))
            if args.update:
                lock['release'] = expected
            elif lock.get('release') != expected:
                parser.error('Release metadata differs from the project charter. Run versions --update.')
        if 'release' not in lock:
            parser.error('Initialize the release from the project charter with versions --update.')
        releases = refresh_versions(lock, recipes, args.source_cache)
        if (ROOT / '.git').exists():
            base = json.loads(subprocess.check_output(['git', '-C', ROOT, 'show', 'HEAD:components.lock.json']))
            check_advance(base.get('package_versions', {}), releases)
        if args.update:
            lock['package_versions'] = releases
            write(path, lock)
        if releases != lock.get('package_versions'):
            parser.error('Run versions --update to record the new package versions')
        print(json.dumps(check_versions(lock, recipes), indent=2))
        return
    if args.update or not args.output:
        parser.error('Specify --output for build commands. Only versions accepts --update.')
    if args.command == 'cleanup':
        receipt_path = args.output / 'build-manifest.json'
        receipt = read(receipt_path) if not args.scan and receipt_path.is_file() else {}
        series_dir = distribution_inputs(ROOT, receipt.get('profile', args.profile), args.series)
        days = args.older_than_days if args.older_than_days is not None else (0 if series_dir == ROOT else 7)
        if not math.isfinite(days) or days < 0:
            parser.error('Retention must be finite and nonnegative')
        if args.scan or receipt.get('storage') or series_dir != ROOT:
            print(json.dumps(cleanup(args.output, args.apply, days, args.scan), indent=2))
        else:
            if args.output.is_symlink():
                parser.error('Expected a build directory')
            fd = os.open(args.output, os.O_DIRECTORY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                clean_output(args.output, days, args.apply)
            finally:
                os.close(fd)
        return
    if not args.profile or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-_' for c in args.profile):
        parser.error('Invalid profile identifier')
    inputs = distribution_inputs(ROOT, args.profile, args.series)
    lock = read(inputs / 'components.lock.json')
    lock['components'] = locked_components(lock, args.profile)
    profile, profile_hash = resolve_profile(inputs / 'profiles', args.profile)
    config = read(args.environment) if args.environment else {}
    if args.architecture and config.get('architecture') not in (None, args.architecture):
        parser.error('Requested architecture conflicts with the toolchain')
    if args.architecture:
        config['architecture'] = args.architecture
    if args.command == 'index':
        config['architecture'] = read(args.output / 'build-manifest.json').get('architecture')
    arch = config.get('architecture') or subprocess.check_output(['dpkg', '--print-architecture'], text=True).strip()
    if profile.get('architectures') and arch not in profile['architectures']:
        parser.error('Unsupported architecture for ' + args.profile + ': ' + arch)
    recipes = read(inputs / 'build-recipes.json')
    versions = check_versions(lock, recipes) if inputs == ROOT else {}
    selected = list(profile['components'])
    registry = {r['repository']: r['url'] for r in read(inputs / 'repositories.json')['repositories']}
    builder_commit = args.builder_commit
    if not builder_commit and (ROOT/'builder-commit.txt').is_file():
        builder_commit=(ROOT/'builder-commit.txt').read_text().strip()
    if not builder_commit:
        result = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'],
                                capture_output=True, text=True)
        if result.returncode == 0 and (ROOT / '.git').exists():
            builder_commit = result.stdout.strip()
    if 'xr-image-tools' not in selected:
        if not builder_commit or len(builder_commit) != 40:
            parser.error('Supply --builder-commit for the exact installed builder source')
        # A build system cannot include its own commit in its committed lock.
        # Record it independently, then build its runtime/session package too.
        selected.append('xr-image-tools')
        lock['components']['xr-image-tools'] = dict(repository=registry['xr-image-tools'],
                                                   commit=builder_commit)
    order = [name for name in recipes['order'] if name in selected]
    if args.only:
        unknown = set(args.only) - set(order)
        if unknown:
            parser.error('Components are not selected by this profile: ' + ', '.join(sorted(unknown)))
        order = [name for name in order if name in args.only]
    out = args.output.resolve()
    if args.command != 'index' and out.exists() and not args.resume:
        parser.error('Choose a new output directory, or explicitly resume the same locked build')
    if args.command in ['build', 'checkout']:
        space_guard = Guard(out)
        space_guard.acquire()
    out.mkdir(parents=True, exist_ok=True)
    if args.command != 'index':
        lock_fd = os.open(out, os.O_DIRECTORY)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    receipt = dict(schema=1, profile=args.profile,
                   profile_sha256=profile_hash, architecture=arch,
                   component_lock_sha256=digest(inputs / 'components.lock.json'),
                   recipes_sha256=digest(inputs / 'build-recipes.json'),
                   components={name: lock['components'][name] for name in selected},
                   build_order=order, packages=[], hardware_validated=False,
                   device_write_performed=False)
    receipt_path = out / 'build-manifest.json'
    if args.resume:
        before = read(receipt_path)
        if before.get('profile_sha256') not in (None, receipt['profile_sha256']):
            parser.error('Resume would mix different profile inputs')
        if before.get('architecture', arch) != arch:
            parser.error('Resume would mix architectures')
        for field in ['component_lock_sha256', 'recipes_sha256', 'profile', 'components']:
            if before[field] != receipt[field]:
                parser.error('Resume would mix different build inputs: ' + field)
        receipt = before
    if args.command == 'index':
        receipt = read(receipt_path)
        if versions and (receipt['component_lock_sha256'] != digest(inputs / 'components.lock.json')
                         or receipt['recipes_sha256'] != digest(inputs / 'build-recipes.json')):
            raise ValueError('Cannot index packages from different release inputs')
        rows = []
        for item in sorted((out / 'packages').glob('*.deb')):
            rows.append(package_info(item, versions))
        text = subprocess.check_output(['dpkg-scanpackages', '--multiversion', '.', '/dev/null'],
                                       cwd=out / 'packages')
        (out / 'packages/Packages').write_bytes(text)
        (out / 'packages/Packages.gz').write_bytes(gzip.compress(text, mtime=0))
        receipt['packages'] = rows
        write(receipt_path, receipt)
        print(json.dumps(dict(packages=len(rows), manifest=str(receipt_path))))
        return
    write(receipt_path, receipt)
    if args.command == 'plan':
        print(json.dumps(receipt, indent=2))
        return
    space_guard.bind(receipt_path)
    sources = out / 'sources'
    sources.mkdir(exist_ok=True)
    # Fetch each selected repository before building any package. Relative Cargo
    # source dependencies consequently refer to a locked sibling, never a
    # checkout selected by cwd, a historical workspace, or a build timestamp.
    for name in selected:
        entry = lock['components'][name]
        repository = entry['repository']
        if repository != registry.get(name):
            raise ValueError('Noncanonical component repository: ' + name)
        destination = sources / name
        if not destination.exists():
            cache = args.source_cache / name if args.source_cache else None
            origin = cache if cache is not None else repository + '.git'
            command(['git', 'clone', '--no-checkout', origin, destination], stdout=subprocess.DEVNULL)
            command(['git', '-C', destination, 'remote', 'set-url', 'origin', repository + '.git'])
            command(['git', '-C', destination, 'checkout', '--detach', entry['commit']],
                    stdout=subprocess.DEVNULL)
        head = subprocess.check_output(['git', '-C', str(destination), 'rev-parse', 'HEAD'], text=True).strip()
        if head != entry['commit']:
            raise ValueError('Source commit changed: ' + name)
        for file, expected in entry.get('public_headers_sha256', {}).items():
            if digest(destination / file) != expected:
                raise ValueError('Public interface digest mismatch: ' + name + '/' + file)
    if args.command == 'checkout':
        space_guard.finish()
        return
    if args.environment:
        if (receipt.get('environment_sha256') is not None and
                receipt['environment_sha256'] != digest(args.environment)):
            raise ValueError('Resume would mix different toolchain or SDK inputs')
        receipt['environment_sha256'] = digest(args.environment)
    env = dict(os.environ)
    env.update(config.get('environment', {}))
    env.update(DEB_BUILD_OPTIONS='nocheck', SOURCE_DATE_EPOCH='0')
    env['XR_OPENVR_INCLUDE_DIR'] = str(sources / 'xr-monado/src/external/openvr_includes')
    sysroot = out / 'sysroot'
    sysroot.mkdir(exist_ok=True)
    prefix = sysroot / 'usr'
    env.update(XR_DEVICE_PREFIX=str(prefix), XR_DEVICE_INCLUDE_DIR=str(prefix / 'include'),
               XR_KERNEL_UAPI_DIR=str(prefix / 'include/xr-kernel'),
               XR_HEXAGONRPC_SOURCE=str(prefix / 'share/xr-hexagonrpc/source'),
               CMAKE_PREFIX_PATH=str(prefix) + (':' + env['CMAKE_PREFIX_PATH'] if env.get('CMAKE_PREFIX_PATH') else ''),
               DEB_CFLAGS_MAINT_APPEND='-I' + str(prefix / 'include'),
               DEB_CXXFLAGS_MAINT_APPEND='-I' + str(prefix / 'include'))
    packages = out / 'packages'
    packages.mkdir(exist_ok=True)
    logs = out / 'logs'
    logs.mkdir(exist_ok=True)
    receipt.setdefault('completed', [])
    receipt.setdefault('external_inputs', [])
    for item in config.get('external_packages', []):
        path = Path(item['path'])
        if digest(path) != item['sha256']:
            raise ValueError('Native dependency package changed: ' + path.name)
        owner = sources / item['source_component']
        for field in ['source_recipe', 'source_lock']:
            if digest(owner / item[field]) != item[field + '_sha256']:
                raise ValueError('Native dependency source recipe changed: ' + path.name)
        destination = packages / path.name
        shutil.copy2(path, destination)
        command(['dpkg-deb', '-x', destination, sysroot], stdout=subprocess.DEVNULL)
        receipt['external_inputs'].append(dict(name=path.name, sha256=item['sha256'],
                                              source_component=item['source_component'],
                                              source_lock_sha256=item['source_lock_sha256']))
    for item in config.get('inputs', []):
        path = Path(item['path'])
        if digest(path) != item['sha256']:
            raise ValueError('Build dependency changed: ' + path.name)
        receipt['external_inputs'].append(dict(name=path.name, sha256=item['sha256']))
    for name in order:
        if name in receipt['completed']:
            continue
        recipe = recipes.get('profile_recipes', {}).get(args.profile, {}).get(
            name, recipes['components'][name])
        component_env = dict(env)
        component_env.update(config.get('components', {}).get(name, {}))
        runtime_members = recipe.get('runtime_members_by_profile', {}).get(args.profile, {})
        runtime_packages_checked = set()
        if runtime_members:
            sdk = component_env.get('XR_MONADO_RUNTIME_TOOLCHAIN') or component_env.get('CMAKE_TOOLCHAIN_FILE')
            if not sdk or not any(Path(i['path']).resolve() == Path(sdk).resolve() for i in config.get('inputs', [])):
                raise ValueError('Supply the digest-locked Direct/runtime CMake toolchain')
            helpers = ROOT / 'tools/debhelper'
            addons = component_env.get('DH_EXTRA_ADDONS')
            component_env.update(
                XR_MONADO_RUNTIME_TOOLCHAIN=str(Path(sdk).resolve()),
                XR_MONADO_RUNTIME_ARCH=arch,
                DH_EXTRA_ADDONS=(addons + ',' if addons else '') + 'xr_verified_runtime',
                PATH=str(helpers) + os.pathsep + component_env['PATH'],
                PERL5LIB=os.pathsep.join(filter(None, (str(helpers), component_env.get('PERL5LIB')))),
            )
        # Component SDK flags may extend the build, but cannot replace its
        # current contracts with headers from another checkout or sysroot.
        for flag in ('DEB_CFLAGS_MAINT_APPEND', 'DEB_CXXFLAGS_MAINT_APPEND'):
            component_env[flag] = '-I' + str(prefix / 'include') + ' ' + component_env.get(flag, '')
        for key in ('XR_DEVICE_PREFIX', 'XR_DEVICE_INCLUDE_DIR', 'XR_KERNEL_UAPI_DIR',
                    'XR_HEXAGONRPC_SOURCE', 'XR_OPENVR_INCLUDE_DIR'):
            component_env[key] = env[key]
        component_env['CMAKE_PREFIX_PATH'] = str(prefix) + ':' + component_env.get('CMAKE_PREFIX_PATH', '')
        if config.get('architecture'):
            rust_target = {'arm64': 'aarch64-unknown-linux-gnu', 'amd64': 'x86_64-unknown-linux-gnu',
                           'riscv64': 'riscv64gc-unknown-linux-gnu'}[arch]
            component_env.setdefault('XR_CARGO_TARGET', rust_target)
            component_env.setdefault('CARGO_BUILD_TARGET', rust_target)
        component_env.setdefault('SDK_DIR', str(prefix / 'share/cargo/registry'))
        for variable, crate in [('XR_COMPONENT_IPC_DIR', 'xr-component-ipc-1.0.0'),
                                ('XR_PROTOCOLS_DIR', 'xr-protocols-1.0.0'),
                                ('XR_SPATIAL_KIT_DIR', 'xr-spatial-kit-0.2.6')]:
            sdk = prefix / 'share/cargo/registry' / crate
            if sdk.is_dir():
                component_env.setdefault(variable, str(sdk))
        if 'LUMEN_BUILD_ROOT' in component_env:
            target = str(Path(component_env['LUMEN_BUILD_ROOT']).resolve() / 'target')
            component_env.update(XR_CARGO_TARGET_DIR=target, CARGO_TARGET_DIR=target)
        else:
            component_env['XR_CARGO_TARGET_DIR'] = str(out / 'cargo-target' / name)
        repo = sources / name
        try:
            with (logs / (name + '.log')).open('w') as log:
                if name == 'xr-wayland':
                    # The component's preparer checks the upstream crate digest and
                    # applies the patches from this exact source checkout.
                    smithay = sources / 'smithay-0.7.0'
                    if not smithay.exists():
                        archive = component_env.get('SMITHAY_CRATE')
                        if not archive:
                            cache = Path(component_env.get('CARGO_HOME', Path.home() / '.cargo'))
                            archive = next(cache.glob('registry/cache/*/smithay-0.7.0.crate'), None)
                        if not archive:
                            raise ValueError('Supply the locked upstream crate with SMITHAY_CRATE')
                        with tempfile.TemporaryDirectory(dir=sources) as temporary:
                            prepared = Path(temporary) / smithay.name
                            command([repo / 'tools/prepare-smithay', archive, prepared],
                                    stdout=log, stderr=subprocess.STDOUT)
                            prepared.rename(smithay)
                cargo_manifest = repo / recipe.get('cargo_manifest', 'Cargo.toml')
                if config.get('cargo_fetch', False) and cargo_manifest.is_file():
                    command(['cargo', 'fetch', '--locked', '--manifest-path', cargo_manifest],
                            env=component_env, stdout=log, stderr=subprocess.STDOUT)
                if recipe['kind'] == 'cmake-runtime':
                    build = out / 'cmake' / name
                    stage = out / 'runtime' / name
                    argv = ['cmake', '-S', repo, '-B', build, '-G', 'Ninja']
                    argv += recipe['configure']
                    toolchain = config.get('cmake_toolchain')
                    if toolchain:
                        if not any(item['path'] == toolchain for item in config.get('inputs', [])):
                            raise ValueError('CMake toolchain requires a digest-locked input')
                        argv.append('-DCMAKE_TOOLCHAIN_FILE=' + toolchain)
                    command(argv, env=component_env, stdout=log, stderr=subprocess.STDOUT)
                    command(['cmake', '--build', build, '--parallel',
                             str(config.get('jobs', 4)), '--target'] + recipe['targets'],
                            env=component_env, stdout=log, stderr=subprocess.STDOUT)
                    for source, destination in recipe['files'].items():
                        target = stage / destination
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(build / source, target)
                    manifest = stage / 'share/openxr/1/openxr_monado.json'
                    manifest.parent.mkdir(parents=True, exist_ok=True)
                    write(manifest, {'file_format_version': '1.0.0', 'runtime': {
                        'library_path': '../../../lib/libopenxr_monado.so'}})
                    receipt.setdefault('runtime_artifacts', {})[name] = {
                        str(path.relative_to(stage)): digest(path)
                        for path in sorted(stage.rglob('*')) if path.is_file()}
                elif recipe['kind'] == 'kernel-device':
                    device = recipe['device']
                    if device not in ('a081', 'vr700'):
                        raise ValueError('Unknown kernel device: ' + device)
                    kernel_out = out / 'kernel' / name
                    (out / 'upstream').mkdir(exist_ok=True)
                    component_env.update({
                        'XR_SOURCE_DIR': str(out / 'upstream' / name),
                        'XR_BUILD_DIR': str(kernel_out / 'build'),
                        'XR_DEB_VERSION': recipe['version'],
                        'XR_KERNEL_DEVICE': device,
                    })
                    command([repo / 'packaging/build-debs.sh', '--device', device],
                            env=component_env, stdout=log, stderr=subprocess.STDOUT)
                    artifacts = list(kernel_out.glob('*.deb'))
                    artifacts += list((kernel_out / 'packages').glob('*.deb'))
                    if not artifacts:
                        raise ValueError('Kernel build produced no Debian packages')
                    for item in artifacts:
                        destination = packages / item.name
                        if destination.exists() and digest(destination) != digest(item):
                            raise ValueError('Conflicting kernel package: ' + item.name)
                        shutil.copy2(item, destination)
                elif recipe['kind'] == 'kernel-uapi':
                    argv = [sys.executable, repo / 'packaging/build-uapi-deb.py', '--output', packages,
                            '--version', recipe['version']]
                    command(argv, env=component_env, stdout=log, stderr=subprocess.STDOUT)
                elif recipe['kind'] == 'source':
                    # Locked dependency recipes consumed by a later component.
                    pass
                elif recipe['kind'] == 'component-script':
                    script = repo / recipe['script']
                    if not script.resolve().is_relative_to(repo.resolve()):
                        raise ValueError('Component build script escapes its source owner')
                    command([sys.executable, script, '--output', out / 'component-build' / name,
                             '--packages', packages, '--sources', sources],
                            env=component_env, stdout=log, stderr=subprocess.STDOUT)
                elif recipe['kind'] in ('debian', 'mesa'):
                    source = repo
                    if name == 'vultra-compositor' and 'package_versions' in lock:
                        linked_path = out / 'linked-components.json'
                        write(linked_path, {key: lock['package_versions'][key]['version']
                                             for key in ('hyperspace-wm', 'xr-protocols')})
                        component_env['XR_LINKED_COMPONENTS_FILE'] = str(linked_path.resolve())
                    if name == 'xr-session-manager' and inputs == ROOT:
                        release_path = out / 'xr-release.json'
                        write(release_path, lock['release'])
                        component_env['XR_RELEASE_FILE'] = str(release_path.resolve())
                    if recipe['kind'] == 'mesa':
                        source = out / 'upstream' / name
                        if not source.exists():
                            source.parent.mkdir(exist_ok=True)
                            argv = [sys.executable, repo / 'tools/prepare-source.py', '--output', source]
                            if component_env.get('XR_MESA_UPSTREAM_CACHE'):
                                argv += ['--upstream-repo', component_env['XR_MESA_UPSTREAM_CACHE']]
                            command(argv, env=component_env, stdout=log, stderr=subprocess.STDOUT)
                    builds = [source / p for p in recipe.get('directories', ['.'])]
                    for step, work in enumerate(builds):
                        changes = logs / (name + '-' + str(step) + '.changes')
                        argv = ['dpkg-buildpackage', '-b', '-us', '-uc', '--changes-file=' + str(changes)]
                        if config.get('architecture'):
                            argv.append('-a' + config['architecture'])
                        if config.get('external_dependency_check') == 'explicit-cross-sysroot':
                            argv.append('-d')
                        command(argv, cwd=work, env=component_env, stdout=log, stderr=subprocess.STDOUT)
                        uploads = Parser().parsestr(changes.read_text())['Checksums-Sha256']
                        for row in uploads.splitlines():
                            if not row.strip():
                                continue
                            checksum, size, filename = row.split()
                            if not filename.endswith('.deb'):
                                continue
                            if Path(filename).name != filename:
                                raise ValueError('Invalid package path in changes file')
                            item = work.parent / filename
                            info = package_info(item, versions)
                            if info['sha256'] != checksum or info['bytes'] != int(size):
                                raise ValueError('Build output differs from changes file: ' + filename)
                            destination = packages / item.name
                            if destination.exists() and digest(destination) != info['sha256']:
                                raise ValueError('Conflicting package payload: ' + item.name)
                            shutil.copy2(item, destination)
                            command(['dpkg-deb', '-x', destination, sysroot], stdout=log)
                            for member, expected in runtime_members.get(info['package'], {}).items():
                                if digest(sysroot / member) != expected:
                                    raise ValueError('Rebuilt runtime member differs from the tested profile: ' + member)
                            if info['package'] in runtime_members:
                                runtime_packages_checked.add(info['package'])
                elif recipe['kind'] == 'vendor':
                    cache = component_env.get('XR_VENDOR_CACHE')
                    if not cache:
                        raise ValueError('Provide the verified XR_VENDOR_CACHE for OEM package inputs')
                    work = out / 'vendor-packages'
                    command([sys.executable, repo / 'tools/build-debs.py', '--cache', cache,
                             '--lock', sources / 'openkylin-xr-integration/devices' / profile.get('device', 'a081') / 'vendor.lock.json',
                             '--output', work], env=component_env, stdout=log, stderr=subprocess.STDOUT)
                    for item in work.glob('*.deb'):
                        shutil.copy2(item, packages / item.name)
                        command(['dpkg-deb', '-x', packages / item.name, sysroot], stdout=log)
                else:
                    raise ValueError('Unknown recipe kind for ' + name)
            if runtime_members:
                if runtime_packages_checked != set(runtime_members):
                    raise ValueError('Missing packages for the verified runtime profile')
                receipt.setdefault('verified_runtime_members', {})[name] = runtime_members
                generation, = work.glob('obj-*/xr-runtime-bindings/generation.json')
                receipt.setdefault('runtime_binding_generation', {})[name] = read(generation)
        except (subprocess.CalledProcessError, ValueError) as error:
            receipt.setdefault('failures', {})[name] = str(error)
            write(receipt_path, receipt)
            if not args.keep_going:
                raise
            print('Failed ' + name + ': ' + str(error), flush=True)
            continue
        receipt.setdefault('compiler_project_headers', {})[name] = audit_project_headers(
            repo, sources, prefix, lock, recipe.get('required_compiler_headers', []))
        receipt.setdefault('failures', {}).pop(name, None)
        for item in packages.glob('xr-kernel-uapi-dev_*.deb'):
            command(['dpkg-deb', '-x', item, sysroot], stdout=subprocess.DEVNULL)
        receipt['completed'].append(name)
        write(receipt_path, receipt)
        print('Built ' + name, flush=True)
    index_args = [sys.executable, __file__, 'index', '--output', out,
                  '--profile', args.profile, '--series', 'lumen' if inputs == ROOT else 'alpha']
    if builder_commit:
        index_args += ['--builder-commit', builder_commit]
    command(index_args)
    if receipt.get('failures'):
        raise SystemExit('Failed components: ' + ', '.join(receipt['failures']))
    space_guard.finish()


if __name__ == '__main__':
    main()
