#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Select the locked installed packages from the openKylin ARM64 ISO root."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
GENERATED = (
    'bin sbin lib lib64 etc/passwd etc/group etc/gshadow etc/shadow etc/shells etc/subuid etc/subgid '
    'etc/resolv.conf etc/default/locale etc/hostname etc/hosts etc/adjtime etc/ld.so.conf etc/ld.so.cache '
    'etc/fstab etc/machine-id etc/os-release etc/apt dev proc sys tmp run boot root home '
    'var/lib/dpkg/info/format var/lib/dpkg/arch-native var/lib/dpkg/alternatives var/lib/dpkg/triggers '
    'var/lib/dpkg/updates var/lib/dpkg/parts etc/localtime usr/share/zoneinfo/Etc/UTC'
).split()


def relative(name):
    return name.removeprefix('./').lstrip('/').rstrip('/')


def select(meta, packages):
    dpkg = meta / 'var/lib/dpkg'
    selected = set(GENERATED)
    for path in (dpkg / 'info').iterdir():
        # The final suffix identifies the metadata file. Debian package names
        # themselves may contain dots, for example python3.12 and libglib2.0.
        if path.name.rsplit('.', 1)[0].split(':')[0] not in packages:
            continue
        selected.add(str(path.relative_to(meta)))
        if path.suffix == '.list':
            for entry in path.read_text().splitlines():
                name = relative(entry)
                selected.add(name)
                if name.partition('/')[0] in ('bin', 'sbin', 'lib', 'lib64'):
                    selected.add('usr/' + name)
    for alt in (meta / 'etc/alternatives').iterdir():
        if alt.is_symlink() and relative(os.readlink(alt)) in selected:
            selected.add(str(alt.relative_to(meta)))
            selected.add('var/lib/dpkg/alternatives/' + alt.name)
    installed = {}
    for paragraph in (dpkg / 'status').read_text().strip().split('\n\n'):
        name = re.search(r'^Package: (.+)$', paragraph, re.M)[1]
        if name in packages:
            version = re.search(r'^Version: (.+)$', paragraph, re.M)[1]
            if version != packages[name] or 'Status: install ok installed' not in paragraph.splitlines():
                raise ValueError('Base package differs from the lock: ' + name)
            installed[name] = paragraph
    if set(installed) != packages.keys():
        raise ValueError('Packages missing from the source distribution')
    fixed = {'var/lib/dpkg/status': ('\n\n'.join(installed.values())+'\n').encode(), 'etc/machine-id': b''}
    selected.update(fixed)
    for path in tuple(selected):
        selected.update(str(p) for p in Path(path).parents if str(p) != '.')
    return selected, fixed


def build(source, expected, output):
    from lumen_mix_image import digest as file_digest
    if file_digest(source) != expected:
        raise ValueError('Prepared system root differs from the distribution lock')
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        meta = Path(directory)
        # Extract only package metadata, preserving link targets but never
        # materializing a production or complete desktop root.
        subprocess.run(['tar', '-xf', source, '-C', meta, './var/lib/dpkg', './etc/alternatives'], check=True)
        lock = json.loads((ROOT/'systems/openkylin/lumen-mix-base.lock.json').read_text())
        selected, fixed = select(meta, lock['packages'])
        digest = hashlib.sha256()
        with source.open('rb') as original:
            class Reader:
                def read(self, size=-1):
                    block = original.read(size)
                    digest.update(block)
                    return block
            archive = meta / 'base.tar.zst'
            with archive.open('wb') as dest, subprocess.Popen(
                    ['zstd', '-q', '-T3', '-5', '-c'], stdin=subprocess.PIPE, stdout=dest) as encoder:
                with tarfile.open(fileobj=Reader(), mode='r|', bufsize=2**20) as full, tarfile.open(
                        fileobj=encoder.stdin, mode='w|', bufsize=2**20) as target:
                    for entry in full:
                        name = relative(entry.name)
                        # dpkg owns the selected implementation; update-alternatives
                        # also creates the public link, absent from package .list files.
                        if entry.issym():
                            target_name = os.path.normpath(os.path.join(os.path.dirname(name), entry.linkname)).lstrip('/')
                            if target_name.startswith('etc/alternatives/') and target_name in selected:
                                selected.add(name)
                        if name not in selected or name in ('', '.') or entry.isdev() or entry.isfifo():
                            continue
                        if entry.islnk() and relative(entry.linkname) not in selected:
                            raise ValueError('Unselected hard link target for ' + name)
                        if name in fixed:
                            entry.size = len(fixed[name])
                            target.addfile(entry, io.BytesIO(fixed[name]))
                        else:
                            target.addfile(entry, full.extractfile(entry) if entry.isfile() else None)
                encoder.stdin.close()
                if encoder.wait():
                    raise ValueError('Base compression failed')
            for block in iter(lambda: original.read(2**20), b''):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise ValueError('Source base digest differs from the distro lock')
        archive.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('prepared_tar', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    planned = Path(os.environ['LUMEN_BUILD_ROOT']).resolve(strict=True)
    output = args.output.resolve()
    if planned not in output.parents or output.exists():
        parser.error('Choose a new output below LUMEN_BUILD_ROOT')
    lock = json.loads((ROOT / 'systems/openkylin/lumen-mix-base.lock.json').read_text())
    build(args.prepared_tar.resolve(), lock['prepared_tar_sha256'], output)


if __name__ == '__main__':
    main()
