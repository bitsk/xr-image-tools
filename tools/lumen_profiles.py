# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve a hardware overlay on the generic Lumen distribution profile."""
import hashlib
import json
import re


def locked_components(lock, profile):
    """Only a reviewed hardware backend may diverge from the common source lock."""
    components = lock['components'].copy()
    for target, overrides in lock.get('profile_commits', {}).items():
        for name, exception in overrides.items():
            if name != 'xr-monado' or name not in components:
                raise ValueError('Profile cannot override shared component ' + name)
            if not isinstance(exception, dict) or not all(
                    isinstance(exception.get(key), str) and exception[key].strip()
                    for key in ('commit', 'reason', 'merge_when')):
                raise ValueError('Incomplete hardware exception for ' + name)
            commit = exception['commit']
            if not re.fullmatch('[0-9a-f]{40}', commit) or commit == components[name]['commit']:
                raise ValueError('Invalid or redundant profile commit for ' + name)
            if target == profile:
                components[name] = dict(components[name], commit=commit)
    return components


def distribution_inputs(root, profile, series):
    """Keep existing Alpha profiles on their published inputs and select Lumen overlays directly."""
    alpha = root / 'series' / 'alpha'
    if series == 'alpha' or (series is None and (alpha / 'profiles' / (profile + '.json')).is_file()):
        return alpha
    return root


def resolve(profiles, name):
    if not re.fullmatch(r'[a-z0-9_-]+', name):
        raise ValueError('Invalid profile identifier')
    content = (profiles / (name + '.json')).read_bytes()
    overlay = json.loads(content)
    parent = overlay.get('extends')
    if parent is None:
        return overlay, hashlib.sha256(content).hexdigest()
    if parent != 'lumen-core-generic' or name == parent:
        raise ValueError('Lumen overlays require the generic base profile')
    base, parent_hash = resolve(profiles, parent)
    result = {**base, **overlay}
    for key in ('components', 'packages', 'vendor_bundles'):
        result[key] = list(dict.fromkeys([*base.get(key, []), *overlay.get(key, [])]))
    if not set(result['architectures']) <= set(base['architectures']):
        raise ValueError('Overlay architecture outside the generic core')
    return result, hashlib.sha256(parent_hash.encode() + b'\0' + content).hexdigest()
