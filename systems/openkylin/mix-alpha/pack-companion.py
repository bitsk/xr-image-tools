#!/usr/bin/env python3
"""Package the Chinese guide, installer, generic signed APK."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import os
import re

p = argparse.ArgumentParser(description=__doc__)
for arg in ('build', 'archives', 'guide', 'apk'):
    p.add_argument('--' + arg, type=Path, required=True)
p.add_argument('--revision', required=True)
p.add_argument('--board', choices=('MIX', 'VR700'), default='MIX')
a = p.parse_args()
if not re.fullmatch(r'r[1-9][0-9]*(?:\.[1-9][0-9]*)?', a.revision):
    p.error('Expected a revision such as r3')
recipe = Path(__file__).resolve().parent
name = 'openKylin-3.0-Spatial-Alpha-' + a.board
installer = 'install-' + a.board.lower() + '.py'
archive = f'{name}-{a.revision}.tar.xz'
companion = f'{name}-{a.revision}-docs-scripts.tar.xz'
apk_digest = '2652d09c702a40c50d6fecc22a8f0d9e74671ba474bbea3fd8673fb208183d85'
if hashlib.sha256(a.apk.read_bytes()).hexdigest() != apk_digest:
    p.error('Supply the signed generic A081 Android launcher from the Alpha companion')
sums = (a.build / 'SHA256SUMS').read_bytes()
if sums != (a.archives / 'SHA256SUMS').read_bytes():
    p.error('The image archive and the build belong to different releases')
with tempfile.TemporaryDirectory(dir=a.archives) as temporary:
    stage = Path(temporary)
    shutil.copyfile(recipe / 'install-mix.py', stage / installer)
    shutil.copyfile(a.apk, stage / 'openkylin.apk')
    (stage / 'SHA256SUMS').write_bytes(sums)
    side = archive + '.sha256'
    shutil.copyfile(a.archives / side, stage / side)
    guide = a.guide.read_text()
    if guide.startswith('---\n'):
        guide = guide.split('---\n', 2)[2].lstrip()
    (stage / 'INSTALL.zh-CN.md').write_text(guide)
    db = stage / 'dpkg'
    db.mkdir()
    image = a.build / name / (name + '-arm64.img')
    with (db / 'status').open('wb') as status:
        subprocess.run(['debugfs', '-R', 'cat /var/lib/dpkg/status', image], check=True, stdout=status)
    rows = subprocess.check_output(['dpkg-query', '--admindir=' + str(db), '-W',
                                    '-f=${db:Status-Abbrev}\t${binary:Package}\t${Version}\n'], text=True)
    installed = sorted(line.split('\t', 1)[1] for line in rows.splitlines() if line.startswith('ii '))
    if not installed:
        raise ValueError('No installed packages found in the image')
    (stage / 'PACKAGES.tsv').write_text('package\tversion\n' + '\n'.join(installed) + '\n')
    shutil.rmtree(db)
    manifest = {'release': f'{name}-{a.revision}', 'base': 'original public MIX Alpha',
                'inputs': {n: h for h, n in (line.split() for line in (recipe / 'maintenance-inputs.sha256').read_text().splitlines())},
                'component_sources': json.loads((recipe / 'maintenance-sources.json').read_text()),
                'images': {n: h for h, n in (line.split() for line in sums.decode().splitlines())},
                'image_archive': archive, 'archive_format': 'GNU tar + XZ (CRC64)',
                'source_date_epoch': 1,
                'builder': 'ghcr.io/armbian/docker-armbian-build@sha256:74e4ef4ea7d7d4470465748945e3ef7c001e038d0eb165fa1c6446b7d3bdb5d2',
                'recipe_sha256': {n: hashlib.sha256((recipe / n).read_bytes()).hexdigest() for n in
                                  ('build-maintenance', 'maintenance-inputs.sha256', 'make-root-image', 'normalize-ext4.py',
                                   'init', 'shutdown', 'rebuild-recovery.py', 'pack-release', 'pack-companion.py',
                                   'pack-repair.py', 'install-mix.py', 'mix-alpha-inputs.py', 'imx471-modes.json',
                                   'maintenance-sources.json', 'start-xr', 'make-tracker-config.py', 'mix-alpha-account',
                                   'mix-alpha-repair.service', 'mix-alpha-xr.service', '10-mix-alpha.conf',
                                   'apply-runtime-fixes', 'apply-alpha-update', 'mix-alpha-calibration')},
                'guide_sha256': hashlib.sha256(a.guide.read_bytes()).hexdigest(),
                'apk_sha256': apk_digest}
    if a.board == 'VR700':
        board_recipe = recipe.parent / 'vr700-alpha'
        board_inputs = json.loads((a.build / 'vr700-inputs.json').read_text())
        manifest.update(base='MIX R3.2 published root image', inputs=board_inputs,
                        component_sources=board_inputs['components'])
        manifest['recipe_sha256'] = {
            str(path.relative_to(recipe.parent)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in [*(board_recipe / name for name in ('stage-board.py', 'convert-root',
                         'seal-root', 'recovery.py', 'controller-models.py', 'controller-anchors.json', 'provision', 'vr700-alpha-provision.service')),
                         *(recipe / name for name in ('init', 'shutdown', 'install-mix.py', 'pack-release', 'pack-companion.py'))]}
    (stage / 'release-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    # Grant original binary rights exactly as stated in the distribution guide.
    (stage / 'RELEASE-NOTES.zh-CN.md').write_text(
        '# 奇遇 MIX 空间智能 Alpha ' + a.revision.upper() + '\n\n'
        '镜像内置 ARM64 SteamVR、Gamescope、头部与手柄追踪、空间桌面和姿态观察器。'
        '使用实体手柄时，长按 Home 一秒可重新居中空间桌面。'
        '透视标定在目标机器生成，手势模型可按需导入。'
        '安装、备份和还原见 INSTALL.zh-CN.md。\n\n'
        'SteamVR、原厂固件及外部姿态观察器的再分发适用各权利人的授权条款。\n')
    if a.board == 'VR700':
        (stage / 'RELEASE-NOTES.zh-CN.md').write_text(
            '# VR700 空间智能 Alpha ' + a.revision.upper() + '\n\n'
            '空间桌面、应用、SteamVR 和 Gamescope 以 MIX R3.2 为基准。'
            'VR700 使用四路 OV7251、UART 手柄、52 行短曝光和原厂左右手模型。'
            '安装与还原见 INSTALL.zh-CN.md。\n')
    members = sorted(stage.iterdir())
    def normalize(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ''
        info.mtime = 1
        info.mode = 0o755 if info.name == installer else 0o644
        return info
    packed = stage / companion
    with tarfile.open(packed, 'w:xz', format=tarfile.GNU_FORMAT) as tar:
        for file in members:
            tar.add(file, arcname=file.name, recursive=False, filter=normalize)
    with tarfile.open(packed, 'r:xz') as tar:
        if tar.getnames() != [f.name for f in members] or any(tar.extractfile(f.name).read() != f.read_bytes() for f in members):
            raise ValueError('Companion failed readback')
    (stage / (companion + '.sha256')).write_text(hashlib.sha256(packed.read_bytes()).hexdigest() + '  ' + companion + '\n')
    for file in (packed, stage / (companion + '.sha256')):
        os.replace(file, a.archives / file.name)
