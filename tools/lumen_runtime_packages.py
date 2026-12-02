#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Package the verified portable DSH tree and the MEDIA parser used on MIX."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from lumen_mix_image import digest

DSH = 'a34e2348737bfcb7d5bddbe20cde900034f0dee5e8aae224294e9bbb83108132'
GST = '6ed65df44f101805e2995ad41af0cd19b5f20ae235f66b97cf6d477ac2d85a2d'


def package(stage, out, name, version, dependencies, description, extra=''):
    control = stage / 'DEBIAN/control'
    control.parent.mkdir()
    control.write_text(f'Package: {name}\nVersion: {version}\nArchitecture: arm64\n'
                       f'Maintainer: openKylin XR contributors\nDepends: {dependencies}\n'
                       f'{extra}Description: {description}\n')
    subprocess.run(['dpkg-deb', '--root-owner-group', '-Zzstd', '-z4', '--build', stage,
                    out / f'{name}_{version}_arm64.deb'],
                   env={**os.environ, 'SOURCE_DATE_EPOCH': '0'}, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsh', required=True, type=Path)
    parser.add_argument('--gst', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if digest(args.dsh) != DSH or digest(args.gst) != GST:
        parser.error('Runtime input differs from the signed-image recipe')
    out = args.output.resolve()
    if Path(os.environ['LUMEN_BUILD_ROOT']).resolve(strict=True) not in out.parents:
        parser.error('Use a package directory below LUMEN_BUILD_ROOT')
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp)
        (stage / 'usr').mkdir()
        subprocess.run(['tar', '-xf', args.dsh, '--strip-components=1', '-C', stage / 'usr',
                        'dsh-arm64/lib/node_modules', 'dsh-arm64/bin/dsh'], check=True)
        package(stage, out, 'xr-dsh-runtime', '0.2.2~rc.3', 'nodejs (= 24.13.0-1nodesource1)',
                'Managed portable DSH runtime for Lumen')
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp)
        lib = 'usr/lib/aarch64-linux-gnu/gstreamer-1.0/libgstvideoparsersbad.so'
        members = {'./' + lib: lib,
                   './usr/share/doc/gstreamer1.0-plugins-bad/copyright':
                       'usr/share/doc/xr-gstreamer-videoparsers/copyright'}
        with subprocess.Popen(['dpkg-deb', '--fsys-tarfile', args.gst], stdout=subprocess.PIPE) as src:
            with tarfile.open(fileobj=src.stdout, mode='r|') as files:
                for entry in files:
                    if entry.name in members and entry.isfile():
                        target = stage / members.pop(entry.name)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with target.open('wb') as dst:
                            shutil.copyfileobj(files.extractfile(entry), dst)
            if src.wait() or members:
                raise ValueError('Missing distro GStreamer parser or copyright')
        package(stage, out, 'xr-gstreamer-videoparsers', '1.28.2-ok6+lumen1',
                'libc6, libgstreamer1.0-0, libgstreamer-plugins-base1.0-0, '
                'libgstreamer-plugins-extra1.0-0 (= 1.28.2-ok6), libglib2.0-0t64',
                'openKylin video parsers for AVC and HEVC', 'Conflicts: gstreamer1.0-plugins-bad\n')


if __name__ == '__main__':
    main()
