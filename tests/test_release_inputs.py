# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ReleaseInputsTest(unittest.TestCase):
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
