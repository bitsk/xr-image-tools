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


class ReleaseInputsTest(unittest.TestCase):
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
                              ('lumen-ar-companion', 'amd64')]:
            with tempfile.TemporaryDirectory() as temp:
                plan = json.loads(subprocess.check_output([
                    sys.executable, ROOT / 'tools/components.py', 'plan', '--profile', profile,
                    '--architecture', arch, '--output', Path(temp) / 'plan']))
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

    def test_existing_ambiguous_name_keeps_alpha(self):
        self.check_plan('vr700-kernel', None, ROOT / 'series/alpha')

    def test_shared_name_can_select_lumen(self):
        self.check_plan('vr700-kernel', 'lumen', ROOT)

    def test_lumen_hardware_overlay(self):
        self.check_plan('lumen-board-vr700', None, ROOT)
