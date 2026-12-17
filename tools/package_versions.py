# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep Lumen package versions aligned with locked sources and linked SDKs."""
import hashlib
import json
import re
import subprocess


def fingerprints(lock, recipes):
    graph = recipes['version_inputs']
    result = {}

    def visit(name, path):
        if name in result:
            return result[name]
        if name in path or name not in graph:
            raise ValueError('Invalid version dependency: ' + ' -> '.join(path + [name]))
        inputs = dict(commit=lock['components'][name]['commit'],
                      recipe=recipes['components'][name],
                      profiles={k: v[name] for k, v in recipes.get('profile_recipes', {}).items()
                                if name in v and v[name]['kind'] != 'source'},
                      linked={dep: visit(dep, path + [name]) for dep in graph[name]})
        if name == 'xr-session-manager':
            inputs['release'] = lock['release']
        result[name] = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        return result[name]

    return {name: visit(name, []) for name in graph}


def check_versions(lock, recipes):
    releases = lock.get('package_versions', {})
    expected = fingerprints(lock, recipes)
    changed = [name for name, digest in expected.items()
               if releases.get(name, {}).get('inputs_sha256') != digest]
    if changed or releases.keys() != expected.keys():
        raise ValueError('Stale package versions: ' + ', '.join(changed or sorted(releases.keys() - expected.keys()))
                         + '. Bump affected source versions and run xr-build-components versions --update.')
    return {v['source']: v['version'] for v in releases.values()}


def source_version(repo, commit, kind):
    def show(path):
        return subprocess.check_output(['git', '-C', repo, 'show', commit + ':' + path])

    if kind == 'component-script':
        try:
            import tomllib
        except ImportError:
            import tomli as tomllib
        package = tomllib.loads(show('Cargo.toml').decode())['package']
        return package['name'], package['version']
    fields = subprocess.check_output(['dpkg-parsechangelog', '-l-'], input=show('debian/changelog')).decode()
    return tuple(re.search('^' + field + ': (.+)$', fields, re.M)[1] for field in ('Source', 'Version'))


def check_advance(previous, current):
    errors = []
    for name, old in previous.items():
        if name not in current:
            errors.append(name + ' missing')
            continue
        new = current[name]
        if new == old:
            continue
        if subprocess.run(['dpkg', '--compare-versions', new['version'], 'gt', old['version']]).returncode:
            errors.append(f"{name} {new['version']} must be newer than {old['version']}")
    if errors:
        raise ValueError('Package version must increase for changed inputs:\n' + '\n'.join(errors))


def refresh_versions(lock, recipes, cache):
    releases = {}
    for name, digest in fingerprints(lock, recipes).items():
        entry = lock['components'][name]
        source, version = source_version(cache / name, entry['commit'], recipes['components'][name]['kind'])
        releases[name] = dict(source=source, version=version, inputs_sha256=digest)
    check_advance(lock.get('package_versions', {}), releases)
    return releases


def check_binary(versions, source, version):
    if source in versions and version != versions[source]:
        raise ValueError(f"{source} produced {version}, expected {versions[source]}")
