#!/usr/bin/env python3
"""Export locked ARM64 package updates and first-boot files for MIX Alpha."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--packages', type=Path, required=True, help='Verified locked build package directory')
parser.add_argument('--controller-runtime', type=Path, required=True)
parser.add_argument('--old-recovery', type=Path, required=True)
parser.add_argument('--new-recovery', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
recipe = Path(__file__).resolve().parent


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def normalize(member):
    member.uid = member.gid = member.mtime = 0
    member.uname = member.gname = ''
    member.mode = 0o755 if member.isdir() or member.name in ('apply-alpha-update', 'apply-runtime-fixes', 'start-xr', 'mix-alpha-account', 'mix-alpha-calibration') else 0o644
    return member


args.output.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=args.output) as work:
    stage = Path(work)
    packages = stage / 'packages'
    packages.mkdir()
    locked = {n: h for h, n in (line.split() for line in (recipe / 'maintenance-inputs.sha256').read_text().splitlines())}
    for filename in sorted(n for n in locked if n.endswith('.deb')):
        deb = args.packages / filename
        if digest(deb) != locked[filename]:
            raise ValueError(f'Incorrect release package: {filename}')
        shutil.copyfile(deb, packages / filename)
    gamescope = args.packages / 'gamescope'
    if digest(gamescope) != locked['gamescope']:
        raise ValueError('Incorrect upstream Gamescope build')
    shutil.copyfile(gamescope, stage / 'gamescope')
    for name in ('apply-alpha-update', 'make-tracker-config.py', 'mix-alpha-calibration',
                 'apply-runtime-fixes', 'imx471-modes.json', 'mix-alpha-inputs.py', 'maintenance-inputs.sha256', 'mix-alpha-account', 'start-xr', 'mix-alpha-xr.service', '10-mix-alpha.conf'):
        shutil.copy2(recipe / name, stage / name)
    runtime = stage / 'controller-runtime'
    runtime.mkdir()
    for name, expected in locked.items():
        if name.startswith('controller-runtime/'):
            source = args.controller_runtime / Path(name).name
            if digest(source) != expected:
                raise ValueError(f'Incorrect A081 factory library: {source.name}')
            shutil.copyfile(source, stage / name)
    sums = [f'{digest(p)}  {p.relative_to(stage)}\n' for p in sorted(stage.rglob('*')) if p.is_file()]
    (stage / 'payload.sha256').write_text(''.join(sums))
    archive = args.output / 'mix-alpha-repair.tar'
    with tarfile.open(archive, 'w', format=tarfile.GNU_FORMAT) as tar:
        for path in sorted(stage.rglob('*')):
            tar.add(path, arcname=str(path.relative_to(stage)), recursive=False, filter=normalize)
    unit = args.output / 'mix-alpha-repair.service'
    shutil.copyfile(recipe / unit.name, unit)
    manifest = dict(payload_sha256=digest(archive), unit_sha256=digest(unit),
                    previous_recovery_sha256=digest(args.old_recovery),
                    compatible_recovery_sha256=[digest(args.old_recovery),
                        "a29af040f754f9fd1883cfec9789af6ec3c801c9ce93391d10304dc63f9d0749"],
                    recovery_sha256=digest(args.new_recovery))
    (args.output / 'mix-alpha-repair.json').write_text(json.dumps(manifest, indent=2) + '\n')
