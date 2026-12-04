# SPDX-License-Identifier: GPL-3.0-or-later
"""Carry checksum-locked Debian packages into a system composition bundle."""
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import shlex
import re
import subprocess
import tarfile


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(4 * 1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def export(manifest_path, output, selected, lock_digest, requested, expected_build_order, recipes_path=None):
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text())
    if manifest['component_lock_sha256'] != lock_digest:
        raise ValueError('Package manifest and composition use different component locks')
    if set(expected_build_order) - set(manifest.get('completed', [])):
        raise ValueError('The selected runtime source components have not all been built')
    for name, entry in selected.items():
        if manifest['components'].get(name, {}).get('commit') != entry['commit']:
            raise ValueError('Package source commit mismatch: ' + name)
    audits = manifest.get('compiler_project_headers', {})
    if set(expected_build_order) - audits.keys():
        raise ValueError('Package manifest lacks actual compiler input audits')
    if recipes_path is None:
        recipes_path = Path(__file__).resolve().parents[1] / 'build-recipes.json'
    recipes = json.loads(recipes_path.read_text())
    if manifest['recipes_sha256'] != digest(recipes_path):
        raise ValueError('Package compiler requirements and composition recipes differ')
    for name in expected_build_order:
        recipe = recipes.get('profile_recipes', {}).get(manifest['profile'], {}).get(
            name, recipes['components'][name])
        for contract in recipe.get('required_compiler_headers', []):
            record = audits[name].get(contract, {})
            owner = selected.get(record.get('owner'), {})
            wanted = owner.get('public_headers_sha256', {}).get('include/' + contract)
            if not wanted or record.get('sha256') != wanted:
                raise ValueError('Required compiler-read contract not verified: ' + contract)
    repository = output / 'packages'
    repository.mkdir()
    architecture = manifest.get('architecture', 'arm64')
    payload_owners = {}
    packages = {}
    dependencies = {}
    for item in manifest['packages']:
        name = item['file']
        if Path(name).name != name or not name.endswith('.deb'):
            raise ValueError('Invalid package filename')
        source = manifest_path.parent / 'packages' / name
        if not source.is_file() or source.is_symlink() or digest(source) != item['sha256']:
            raise ValueError('Package payload digest mismatch: ' + name)
        identity = subprocess.check_output(
            ['dpkg-deb', '--show', '--showformat=${Package}\n${Version}\n${Architecture}\n', source],
            text=True).splitlines()
        if identity != [item['package'], item['version'], item['architecture']]:
            raise ValueError('Package control fields differ from receipt: ' + name)
        if item['architecture'] not in ('all', architecture):
            raise ValueError('Foreign package in ' + architecture + ' composition: ' + name)
        package = item['package']
        if package in packages:
            raise ValueError('Multiple versions of a selected package: ' + package)
        packages[package] = item['version']
        dependencies[package] = subprocess.check_output(
            ['dpkg-deb', '-f', str(source), 'Pre-Depends', 'Depends'], text=True)
        process = subprocess.Popen(['dpkg-deb', '--fsys-tarfile', str(source)], stdout=subprocess.PIPE)
        try:
            with tarfile.open(fileobj=process.stdout, mode='r|') as archive:
                for member in archive:
                    if member.isdir():
                        continue
                    path = str(Path(member.name.removeprefix('./')))
                    if path.startswith('/') or '..' in Path(path).parts:
                        raise ValueError('Invalid package member: ' + path)
                    previous = payload_owners.setdefault(path, package)
                    if previous != package:
                        raise ValueError('Competing package owners: ' + path + ': ' + previous + '/' + package)
            if process.wait() != 0:
                raise ValueError('Cannot read Debian package: ' + name)
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.kill()
                process.wait()
        shutil.copyfile(source, repository / name)
    selected = set(requested)
    pending = list(requested)
    while pending:
        name = pending.pop()
        if name not in packages:
            raise ValueError('Profile requests an unbuilt package: ' + name)
        text = re.sub(r'(?m)^(?:Pre-Depends|Depends):\s*', '', dependencies[name])
        for group in text.split(','):
            alternatives = [re.match(r'\s*([a-z0-9][a-z0-9+.-]*)', part)
                            for part in group.split('|')]
            local = [match.group(1) for match in alternatives
                     if match and match.group(1) in packages]
            if local:
                # Local components have one implementation/version in a bundle.
                # Pin transitive components too, so an installed candidate cannot
                # silently keep a different old application implementation.
                dependency = local[0]
                if dependency not in selected:
                    selected.add(dependency)
                    pending.append(dependency)
    pins = [name + '=' + packages[name] for name in sorted(selected)]
    index = subprocess.check_output(['dpkg-scanpackages', '--multiversion', '.', '/dev/null'], cwd=repository)
    (repository / 'Packages').write_bytes(index)
    (repository / 'Packages.gz').write_bytes(gzip.compress(index, mtime=0))
    (repository / 'SHA256SUMS').write_text(''.join(
        item['sha256'] + '  ' + item['file'] + '\n' for item in manifest['packages']))
    (output / 'install-packages.sh').write_text(
        '#!/bin/sh\nset -eu\n'
        'repo=$(CDPATH= cd -- "$(dirname -- "$0")/packages" && pwd)\n'
        '(cd "$repo" && sha256sum --quiet -c SHA256SUMS)\n'
        'list=$(mktemp)\ntrap \'rm -f "$list"\' EXIT HUP INT TERM\n'
        'if [ -f /etc/apt/sources.list ]; then cat /etc/apt/sources.list > "$list"; fi\n'
        'printf "\\ndeb [trusted=yes] file:%s ./\\n" "$repo" >> "$list"\n'
        'apt-get -o Dir::Etc::sourcelist="$list" update\n'
        'apt-get -o Dir::Etc::sourcelist="$list" install --no-install-recommends '
        + ' '.join(shlex.quote(pin) for pin in pins) + '\n')
    (output / 'install-packages.sh').chmod(0o755)
    return dict(packages=manifest['packages'], requested=pins,
                source_lock_sha256=lock_digest, payload_ownership_checked=True,
                installed_into_base=False, activation_performed=False)
