# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(ROOT / 'tools'))
from lumen_profiles import locked_components
from package_versions import check_advance, check_binary, check_versions, fingerprints


class ReleaseInputsTest(unittest.TestCase):
    def test_package_versions_cover_shared_desktop(self):
        lock = json.loads((ROOT / 'components.lock.json').read_text())
        recipes = json.loads((ROOT / 'build-recipes.json').read_text())
        versions = check_versions(lock, recipes)
        core = json.loads((ROOT / 'profiles/lumen-core-generic.json').read_text())
        self.assertTrue(set(core['components']).issubset(recipes['version_inputs']))
        self.assertEqual(versions['xr-shell'], lock['package_versions']['vultra-compositor']['version'])
        check_binary(versions, 'xr-shell', versions['xr-shell'])
        with self.assertRaisesRegex(ValueError, 'xr-shell produced'):
            check_binary(versions, 'xr-shell', '0.0.1')

    def test_release_identity_is_part_of_the_session_build(self):
        lock = json.loads((ROOT / 'components.lock.json').read_text())
        recipes = json.loads((ROOT / 'build-recipes.json').read_text())
        self.assertTrue(all(lock['release'][k] for k in ('name', 'version', 'codename')))
        lock['release']['version'] += '.test'
        with self.assertRaisesRegex(ValueError, 'xr-session-manager'):
            check_versions(lock, recipes)

    def test_linked_sdk_invalidates_consumers(self):
        lock = json.loads((ROOT / 'components.lock.json').read_text())
        recipes = json.loads((ROOT / 'build-recipes.json').read_text())
        before = fingerprints(lock, recipes)
        lock['components']['xr-spatial-kit']['commit'] = 'a' * 40
        after = fingerprints(lock, recipes)
        for name in ('xr-spatial-kit', 'xr-settings', 'xr-dock', 'xr-system-ui',
                     'hyperspace-wm', 'vultra-compositor', 'xr-agent-dsh'):
            self.assertNotEqual(before[name], after[name], name)
        self.assertEqual(before['xr-synapse'], after['xr-synapse'])
        with self.assertRaisesRegex(ValueError, 'xr-settings'):
            check_versions(lock, recipes)
        recipes['version_inputs']['xr-protocols'] = ['xr-spatial-kit']
        with self.assertRaisesRegex(ValueError, 'Invalid version dependency'):
            fingerprints(lock, recipes)

    def test_debian_version_order(self):
        def entry(version, digest):
            return {'desktop': dict(source='desktop', version=version, inputs_sha256=digest)}
        old = entry('1.0~lumen9', 'a')
        check_advance(old, old)
        check_advance(old, entry('1.0~lumen10', 'b'))
        check_advance(old, entry('1.0', 'b'))
        for version in ('1.0~lumen8', '1.0~lumen9', '1.0~lumen09'):
            with self.assertRaisesRegex(ValueError, 'desktop'):
                check_advance(old, entry(version, 'b'))
        with self.assertRaisesRegex(ValueError, 'missing'):
            check_advance(old, {})

    def test_single_upper_stack(self):
        lock = json.loads((ROOT / 'components.lock.json').read_text())
        for profile in ('lumen-board-mix', 'lumen-board-vr700', 'lumen-ar-companion'):
            resolved = locked_components(lock, profile)
            for name, entry in lock['components'].items():
                if name != 'xr-monado':
                    self.assertEqual(resolved[name], entry)
        shared = ('xr-protocols', 'xr-spatial-kit', 'hyperspace-wm', 'vultra-compositor',
                  'xr-wayland', 'xr-system-ui', 'xr-dock', 'xr-settings', 'xr-session-manager')
        for profile, arch in [('lumen-board-mix', 'arm64'), ('lumen-board-vr700', 'arm64'),
                              ('lumen-ar-companion', 'amd64'), ('streaming-desktop', 'arm64')]:
            with tempfile.TemporaryDirectory() as temp:
                plan = json.loads(subprocess.check_output([
                    sys.executable, ROOT / 'tools/components.py', 'plan', '--profile', profile,
                    '--series', 'lumen', '--architecture', arch, '--output', Path(temp) / 'plan']))
            for name in shared:
                self.assertEqual(plan['components'][name], lock['components'][name])
        overrides = lock['profile_commits']['lumen-ar-companion']
        backend = overrides['xr-monado']
        self.assertEqual(locked_components(lock, 'lumen-ar-companion')['xr-monado']['commit'],
                         backend['commit'])
        for key in ('reason', 'merge_when', 'commit'):
            overrides['xr-monado'] = dict(backend, **{key: ''})
            with self.assertRaises(ValueError):
                locked_components(lock, 'lumen-ar-companion')
        overrides['xr-monado'] = backend
        for name in ('xr-protocols', 'xr-spatial-kit', 'vultra-compositor', 'xr-settings'):
            overrides[name] = backend
            with self.assertRaises(ValueError):
                locked_components(lock, 'lumen-board-mix')
            del overrides[name]

    def check_plan(self, profile, series, expected):
        with tempfile.TemporaryDirectory() as temp:
            args = [sys.executable, ROOT / 'tools/components.py', 'plan', '--profile', profile,
                    '--architecture', 'arm64', '--output', Path(temp) / 'plan']
            if series:
                args.extend(['--series', series])
            plan = json.loads(subprocess.check_output(args))
        for key, name in [('component_lock_sha256', 'components.lock.json'),
                          ('recipes_sha256', 'build-recipes.json')]:
            digest = hashlib.sha256((expected / name).read_bytes()).hexdigest()
            self.assertEqual(plan[key], digest)
        lock = json.loads((expected / 'components.lock.json').read_bytes())['components']
        self.assertEqual(plan['components']['xr-kernel'], lock['xr-kernel'])

    def test_wireless_session_dependencies(self):
        profile = json.loads((ROOT / 'profiles/streaming-desktop.json').read_text())
        self.assertTrue({'xr-settings', 'openkylin-xr-integration', 'xr-session-manager'}
                        .issubset(profile['components']))
        self.assertTrue({'xr-lumen-session', 'xr-environment-aether', 'xr-settings',
                         'xr-shell-session', 'openkylin-xr-companion'}.issubset(profile['packages']))
        self.assertFalse(profile['automatic_service_enable'])
        self.assertEqual(profile['vendor_bundles'], [])

    def test_existing_ambiguous_name_keeps_alpha(self):
        self.check_plan('vr700-kernel', None, ROOT / 'series/alpha')

    def test_shared_name_can_select_lumen(self):
        self.check_plan('vr700-kernel', 'lumen', ROOT)

    def test_lumen_hardware_overlay(self):
        self.check_plan('lumen-board-vr700', None, ROOT)
