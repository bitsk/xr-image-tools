#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Wrap the locked gallery and board ELF artifacts in their verified release packages."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from lumen_mix_image import ROOT, digest


def source(repository, revision, filename):
    return subprocess.check_output(['git', '-C', repository, 'show', f'{revision}:{filename}'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package')
    parser.add_argument('--template', type=Path, required=True)
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, required=True, help='Map installed ELF paths to local release binaries')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    if Path(os.environ['LUMEN_BUILD_ROOT']).resolve(strict=True) not in out.parents:
        parser.error('Use a new package directory below LUMEN_BUILD_ROOT')
    arch_lock = ROOT / 'systems/openkylin'
    recipe = json.loads((arch_lock/'lumen-mix-release-elf.lock.json').read_text())['packages'][args.package]
    entry = next(r for r in json.loads((arch_lock/'lumen-mix-packages.lock.json').read_text())['packages']
                 if r['package'] == args.package)
    if digest(args.template) != recipe['template_sha256'] or recipe['commit'] != entry['commit']:
        parser.error('Template or candidate revision differs from the frozen release recipe')
    bins = json.loads(args.inputs.read_text())
    if bins.keys() != recipe['binaries'].keys():
        parser.error('Supply all of the locked package binaries')
    target = assemble(args.package, args.template, args.repository, recipe, entry, bins, out)
    if digest(target) != entry['sha256']:
        raise ValueError('Rebuilt archive differs from the locked package')


def assemble(package, template, repo, recipe, entry, bins, out):
    """Assemble a release from one template and the specified producer revision."""
    revision = recipe['commit']
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        d = Path(tmp)
        subprocess.run(['dpkg-deb', '-R', template, d], check=True)
        control = d/'DEBIAN/control'
        control.write_text(re.sub(r'^Version: .+$', 'Version: ' + entry['version'], control.read_text(), flags=re.M))
        control.write_text(re.sub(r'^Architecture: .+$', 'Architecture: ' + entry['architecture'],
                                  control.read_text(), flags=re.M))
        if 'depends' in recipe:
            control.write_text(re.sub(r'^Depends: .+$', 'Depends: ' + recipe['depends'],
                                      control.read_text(), flags=re.M))
        if 'breaks' in recipe:
            text = control.read_text()
            field = 'Breaks: ' + recipe['breaks']
            if re.search(r'^Breaks:', text, re.M):
                text = re.sub(r'^Breaks: .+$', field, text, flags=re.M)
            else:
                text = text.replace('Description:', field + '\nDescription:', 1)
            control.write_text(text)
        for destination, member in recipe.get('sources', {}).items():
            path = d / destination.lstrip('/')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source(repo, revision, member))
            executable = subprocess.check_output(
                ['git', '-C', repo, 'ls-tree', revision, '--', member]).startswith(b'100755 ')
            path.chmod(0o755 if executable else 0o644)
        if 'postinst' in recipe:
            path = d / 'DEBIAN/postinst'
            generated = path.read_bytes()
            marker = b'# Automatically added by dh_'
            # Keep the template's debhelper actions when adding the source hook.
            offset = generated.index(marker)
            script = source(repo, revision, recipe['postinst'])
            if script.count(b'#DEBHELPER#') != 1:
                raise ValueError('Expected one debhelper insertion point')
            path.write_bytes(script.replace(b'#DEBHELPER#', generated[offset:].rstrip()))
            path.chmod(0o755)
        for destination, f in bins.items():
            f = Path(f)
            if digest(f) != recipe['binaries'][destination]:
                raise ValueError('Release ELF digest differs: ' + destination)
            dest = d / destination.lstrip('/')
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dest)
            dest.chmod(0o755)
        if package == 'xr-window-server':
            (d/'usr/lib/xr/wayland/application-service.py').write_bytes(
                source(repo, revision, 'tools/application-service.py'))
        if package == 'xr-runtime-passthrough':
            where = 'usr/lib/aarch64-linux-gnu/xr/passthrough'
            text = source(repo,revision,'compat/passthrough/layer.json.in').decode()
            layer = json.loads(text.replace('@XROS_LAYER_LIBRARY@', '/' + where + '/libxros-passthrough.so'))
            (d/where/'explicit.d/layer.json').write_text(json.dumps(layer,indent=2)+'\n')
        docs = d/'usr/share/doc'/package
        docs.mkdir(parents=True,exist_ok=True)
        (docs/'copyright').write_bytes(source(repo,revision,'debian/copyright'))
        (docs/'changelog.Debian.gz').write_bytes(gzip.compress(source(repo,revision,'debian/changelog'),mtime=0))
        sums = []
        for f in sorted(d.rglob('*')):
            if f.is_file() and not f.is_symlink() and 'DEBIAN' not in f.relative_to(d).parts:
                sums.append(f'{hashlib.md5(f.read_bytes()).hexdigest()}  {f.relative_to(d)}\n')
        (d/'DEBIAN/md5sums').write_text(''.join(sums))
        target = out/entry['file']
        subprocess.run(['dpkg-deb','--root-owner-group','-Zzstd','-z5','--build',d,target],
                       env={**os.environ,'SOURCE_DATE_EPOCH':'0'},check=True)
        return target


if __name__ == '__main__':
    main()
