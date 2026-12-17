#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Package local endpoint detection and synthesis for the Zhiwei capsule."""
import argparse
from pathlib import Path
import shutil
import tarfile
import tempfile

from lumen_runtime_packages import digest, package

LOCK = Path(__file__).resolve().parents[1] / 'systems/openkylin/zhiwei-dialog.sha256'


def build(inputs, output):
    for line in LOCK.read_text().splitlines():
        checksum, name = line.split()
        if digest(inputs / name) != checksum:
            raise ValueError('Unexpected dialog resource ' + name)
    output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        root = Path(tmp)
        resources = root / 'usr/share/xr-zhiwei-speech/dialog'
        resources.mkdir(parents=True)
        shutil.copyfile(LOCK, resources / 'inputs.sha256')
        shutil.copyfile(inputs / 'silero_vad.onnx', resources / 'silero_vad.onnx')
        for name in ('xlow.onnx', 'xlow.onnx.json'):
            shutil.copyfile(inputs / name, resources / name)
        private = root / 'usr/libexec/xr-agent-dsh/piper'
        private.mkdir(parents=True)
        with tarfile.open(inputs / 'piper-arm64.tgz') as archive:
            for member in archive:
                name = Path(member.name).relative_to('piper')
                if '..' in name.parts:
                    raise ValueError('Invalid voice runtime path')
                if not member.isfile() or not (name.name == 'piper' or name.name.startswith('lib') and
                        '.so.' in name.name or name.parts[0] == 'espeak-ng-data'):
                    continue
                dest = private / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as src, dest.open('wb') as dst:
                    shutil.copyfileobj(src, dst)
        for path in root.rglob('*'):
            path.chmod(0o755 if path.is_dir() or path.name == 'piper' else 0o644)
        for name in ('libespeak-ng.so.1', 'libpiper_phonemize.so.1'):
            library, = private.glob(name + '.*')
            (private / name).symlink_to(library.name)
        package(root, output, 'xr-zhiwei-dialog', '1.0-2',
                'xr-zhiwei-speech (= 2.0.4-1), pipewire-bin, libpipewire-0.3-modules, '
                'libspa-0.2-modules, wireplumber',
                'Local Mandarin playback and voice activity detection for Zhiwei')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    build(args.inputs, args.output)
