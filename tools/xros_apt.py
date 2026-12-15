#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Create a relocatable local APT archive from verified Lumen build receipts."""
import argparse
import gzip
import re
from pathlib import Path
import shutil
import subprocess
import tempfile

from components import ROOT, digest, package_info, read, write
from lumen_profiles import locked_components, resolve


def records(raw):
    return [dict(line.split(': ', 1) for line in record.splitlines()
                 if line and not line.startswith((' ', '\t')) and ': ' in line)
            for record in raw.strip().split('\n\n') if record]


def populate(root, lock, manifests, signer, base_packages):
    source_lock = read(ROOT / 'components.lock.json')
    source_hash = digest(ROOT / 'components.lock.json')
    recipe_hash = digest(ROOT / 'build-recipes.json')
    registry = read(ROOT / 'repositories.json')['repositories']
    builder = ROOT / 'builder-commit.txt'
    commit = builder.read_text().strip() if builder.exists() else subprocess.check_output(
        ['git', '-C', ROOT, 'rev-parse', 'HEAD'], text=True).strip()
    source_lock['components']['xr-image-tools'] = dict(repository='https://github.com/bitsk/xr-image-tools', commit=commit)
    packages = {}
    for path in manifests:
        build = read(path)
        locks = locked_components(source_lock, build['profile'])
        layer = next((name for name, spec in lock['layers'].items()
                      if spec['profile'] == build['profile']), None)
        if layer is None:
            raise ValueError('Build profile has no assigned distribution layer')
        spec = lock['layers'][layer]
        profile, stamp = resolve(ROOT / 'profiles', spec['profile'])
        if (build['component_lock_sha256'] != source_hash or build['recipes_sha256'] != recipe_hash
                or build['profile_sha256'] != stamp or build['architecture'] not in spec['architectures']):
            raise ValueError('Build receipt does not match the release matrix')
        # An overlay publishes its own packages. The client enables core separately.
        selected = set(read(ROOT / 'profiles' / (spec['profile'] + '.json'))['packages'])
        if layer == 'core':
            selected.update(n for repo in registry if repo['repository'] in profile['components']
                            for n in repo['binary_packages'] if n.startswith('librust-'))
        for item in build['packages']:
            name = item['package']
            dynamic_kernel = layer.startswith('board-') and re.fullmatch(r'linux-image-[0-9][a-z0-9.+~-]+', name)
            if name not in selected and not dynamic_kernel:
                continue
            owner = [repo['repository'] for repo in registry
                     if repo['repository'] in [*profile['components'], 'xr-image-tools']
                     and (name in repo['binary_packages'] or (dynamic_kernel and repo['repository'] == 'xr-kernel'))]
            if (len(owner) != 1 or owner[0] not in build['completed'] or owner[0] in build.get('failures', {})
                    or owner[0] not in build.get('compiler_project_headers', {})
                    or build['components'][owner[0]] != locks[owner[0]]):
                raise ValueError('Unverified package owner for ' + name)
            for header in read(ROOT / 'build-recipes.json')['components'][owner[0]].get('required_compiler_headers', []):
                header_record = build['compiler_project_headers'][owner[0]].get(header, {})
                wanted = locks.get(header_record.get('owner'), {}).get('public_headers_sha256', {}).get('include/' + header)
                if not wanted or header_record.get('sha256') != wanted:
                    raise ValueError('Missing compiler input for ' + name)
            filename = item['file']
            if Path(filename).name != filename or not filename.endswith('.deb'):
                raise ValueError('Invalid package filename')
            src = path.parent / 'packages' / filename
            if src.is_symlink() or package_info(src) != item or item['architecture'] not in ('all', build['architecture']):
                raise ValueError('Package contents differ from build receipt: ' + name)
            key = (layer, name, item['version'], item['architecture'])
            rel = Path('pool') / layer / filename
            row = dict(item, layer=layer, file=str(rel), component=owner[0], commit=locks[owner[0]]['commit'])
            if key in packages and packages[key] != row:
                raise ValueError('Conflicting immutable package: ' + name)
            dest = root / rel
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
            elif digest(dest) != row['sha256']:
                raise ValueError('Package filename collision: ' + filename)
            packages[key] = row
    if base_packages:
        for pin in lock['external_base_packages']:
            filename = pin['file']
            if Path(filename).name != filename:
                raise ValueError('Invalid base package filename')
            src = base_packages / filename
            if not src.is_file() or src.is_symlink():
                raise ValueError('Missing locked base package: ' + filename)
            info = package_info(src)
            if any(info[key] != pin[key] for key in ('package', 'version', 'architecture', 'sha256')):
                raise ValueError('Base package differs from release lock: ' + filename)
            rel = Path('pool/base') / filename
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, root / rel)
            key = ('base', info['package'], info['version'], info['architecture'])
            packages[key] = dict(info, file=str(rel), layer='base', upstream=pin['upstream'])
    if not packages:
        raise ValueError('No selected packages in these receipts')
    publish(root, lock, packages, signer, source_hash, recipe_hash)


def publish(root, lock, packages, signer, source_hash, recipe_hash):
    dist = root / 'dists' / lock['suite']
    for layer in lock['layers']:
        pool = Path('pool') / layer
        (root / pool).mkdir(parents=True, exist_ok=True)
        output = subprocess.check_output(['dpkg-scanpackages', '--multiversion', str(pool), '/dev/null'], cwd=root, text=True)
        blocks = [block for block in output.rstrip().split('\n\n') if block]
        for arch in lock['architectures']:
            dest = dist / layer / ('binary-' + arch)
            dest.mkdir(parents=True)
            chosen = [block for block in blocks if records(block)[0]['Architecture'] in (arch, 'all')
                      and arch in lock['layers'][layer]['architectures']]
            data = ('\n\n'.join(chosen) + ('\n\n' if chosen else '')).encode()
            (dest / 'Packages').write_bytes(data)
            (dest / 'Packages.gz').write_bytes(gzip.compress(data, mtime=0))
    release = dist / 'Release'
    opts = {'Suite': lock['suite'], 'Codename': lock['suite'], 'Architectures': ' '.join(lock['architectures']),
            'Components': ' '.join(lock['layers']), 'Origin': 'openKylin XR'}
    args = ['apt-ftparchive']
    for name, value in opts.items():
        args.extend(['-o', 'APT::FTPArchive::Release::' + name + '=' + value])
    release.write_bytes(subprocess.check_output(args + ['release', '.'], cwd=dist))
    if signer:
        subprocess.run(['gpg', '--batch', '--local-user', signer, '--clearsign', '--output', dist / 'InRelease', release], check=True)
    lock_file = root / 'repo.lock.json'
    write(lock_file, dict(lock, component_lock_sha256=source_hash, recipes_sha256=recipe_hash,
                                       release_sha256=digest(release), signed=bool(signer),
                                       packages=[packages[key] for key in sorted(packages)]))
    if signer:
        keyring = root / 'archive-keyring.gpg'
        keyring.write_bytes(subprocess.check_output(['gpg', '--batch', '--export', signer]))
        subprocess.run(['gpg', '--batch', '--local-user', signer, '--armor', '--detach-sign',
                        '--output', root / 'repo.lock.json.asc', lock_file], check=True)


def mix_snapshot(root, paths, signer):
    lock = read(ROOT / 'repo.lock.json')
    lock['architectures'] = ['arm64']
    lock['layers'] = {k: dict(v, architectures=['arm64']) for k,v in lock['layers'].items()
                      if k in ('core', 'board-mix', 'base')}
    lock['external_base_packages'] = []
    components = read(ROOT / 'components.lock.json')['components']
    packages = {}
    for row in read(ROOT / 'systems/openkylin/lumen-mix-packages.lock.json')['packages']:
        name = row['package']
        src = Path(paths[name])
        filename = row['file']
        if src.is_symlink() or not src.is_file() or Path(filename).name != filename:
            raise ValueError('Invalid locked package input: ' + name)
        fields = ('package', 'version', 'architecture', 'file', 'sha256', 'bytes')
        if package_info(src) != {field: row[field] for field in fields}:
            raise ValueError('Package differs from the MIX snapshot: ' + name)
        component = row.get('component')
        if component and components[component]['commit'] != row['commit']:
            raise ValueError('Producer revision differs from the image lock: ' + name)
        rel = Path('pool') / row['layer'] / filename
        if row['layer'] not in lock['layers'] or row['architecture'] not in ('arm64','all'):
            raise ValueError('Package is outside the MIX matrix: ' + name)
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        packages[(row['layer'], name, row['version'], row['architecture'])] = dict(row, file=str(rel))
    publish(root, lock, packages, signer, digest(ROOT/'components.lock.json'), digest(ROOT/'build-recipes.json'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--manifest', action='append', type=Path)
    inputs.add_argument('--mix-packages', type=Path,
                        help='Per-package local paths for the pinned ARM64 MIX appliance')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--base-packages', type=Path, help='Directory containing the pinned external base packages')
    parser.add_argument('--signing-key', help='GPG identity for InRelease')
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error('Choose a new archive directory')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        stage = Path(temp) / 'archive'
        stage.mkdir()
        if args.mix_packages:
            if not args.signing_key:
                parser.error('The cold-boot MIX appliance requires a signed archive')
            mix_snapshot(stage, read(args.mix_packages), args.signing_key)
        else:
            populate(stage, read(ROOT / 'repo.lock.json'), args.manifest, args.signing_key, args.base_packages)
        stage.rename(args.output)


if __name__ == '__main__':
    main()
