#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Package pinned local Mandarin ASR resources privately alongside the capsule."""
import argparse
from pathlib import Path
import shutil
import tarfile
import tempfile
import zipfile

from lumen_runtime_packages import digest, package

LOCK = Path(__file__).resolve().parents[1] / 'systems/openkylin/zhiwei-speech.sha256'


def build(inputs, output):
    archives = []
    for line in LOCK.read_text().splitlines():
        checksum, filename = line.split()
        path = inputs / filename
        if digest(path) != checksum:
            raise ValueError('Speech input differs from the release lock: ' + filename)
        archives.append(path)
    output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        root = Path(tmp)
        private = root / 'usr/libexec/xr-agent-dsh'
        docs = root / 'usr/share/doc/xr-zhiwei-speech'
        models = root / 'usr/share/xr-zhiwei-speech'
        for folder in (private, docs, models):
            folder.mkdir(parents=True)
        shutil.copyfile(LOCK, docs / 'inputs.sha256')
        for path in archives:
            if path.suffix == '.whl':
                with zipfile.ZipFile(path) as wheel:
                    wheel.extractall(private)
            elif path.name == 'paraformer.tar.bz2':
                prefix = 'sherpa-onnx-paraformer-zh-small-2024-03-09/'
                with tarfile.open(path) as archive:
                    for filename in ('model.int8.onnx', 'tokens.txt', 'README.md'):
                        dest = (docs if filename == 'README.md' else models) / filename
                        with archive.extractfile(prefix + filename) as source, dest.open('wb') as out:
                            shutil.copyfileobj(source, out)
            else:
                raise ValueError('Unknown speech resource')
        if not (private / 'sherpa_onnx/lib/libonnxruntime.so').is_file():
            raise ValueError('Missing ONNX runtime')
        shutil.copyfile(next(private.glob('sherpa_onnx-*.dist-info/licenses/LICENSE*')), docs / 'copyright')
        package(root, output, 'xr-zhiwei-speech', '2.0.4-1',
                'python3 (>= 3.12), python3 (<< 3.13), pipewire-bin, libstdc++6, libc6, libgcc-s1',
                'Private ARM64 sherpa-onnx runtime and offline Mandarin Paraformer for Zhiwei',
                'Breaks: xr-agent-dsh (<< 1.0.0~lumen9)\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    build(args.inputs, args.output)
