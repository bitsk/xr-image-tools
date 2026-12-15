# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve a hardware overlay on the generic Lumen distribution profile."""
import hashlib
import json
import re


def locked_components(lock, profile):
    """Resolve a host or board revision without changing other hardware baselines."""
    components = lock['components'].copy()
    for name, commit in lock.get('profile_commits', {}).get(profile, {}).items():
        if not re.fullmatch('[0-9a-f]{40}', commit):
            raise ValueError('Invalid profile commit for ' + name)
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
