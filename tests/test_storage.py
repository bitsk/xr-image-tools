import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import storage
import components


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def output(self, name='build'):
        out = self.root / name
        out.mkdir()
        manifest = dict(component_lock_sha256='a' * 64,
                        storage=dict(schema=1, state='complete', updated_at=time.time() - 10 * 86400))
        (out / 'build-manifest.json').write_text(json.dumps(manifest))
        for path in ['sources/component/main.rs', 'packages/component.deb',
                     'logs/component.log', 'image.img', 'private/calibration.json',
                     'sysroot/usr/lib/libexample.so', 'cargo-target/debug/file.o']:
            p = out / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(path.encode())
        return out

    def test_preflight_does_not_create_output_on_full_filesystem(self):
        out = self.root / 'absent'
        guard = storage.Guard(out, dict(reserve_gib=1, working_gib=1))
        with patch('storage.shutil.disk_usage', return_value=type('Usage', (), dict(free=storage.GIB))()):
            with self.assertRaisesRegex(ValueError, 'Insufficient build space'):
                guard.acquire()
        self.assertFalse(out.exists())

    def test_bulk_root_and_missing_separate_mount(self):
        with self.assertRaisesRegex(ValueError, 'bulk_root'):
            storage.Guard(self.root / 'wrong', dict(bulk_root=str(self.root / 'data')))
        with patch('storage.filesystem', return_value=Path('/')):
            with self.assertRaisesRegex(ValueError, 'not mounted separately'):
                storage.Guard(self.root / 'out', dict(require_separate_filesystem=True))

    def test_preview_preserves_every_file_and_apply_keeps_sources_and_artifacts(self):
        out = self.output()
        before = {str(p.relative_to(out)): p.read_bytes() for p in out.rglob('*') if p.is_file()}
        preview = storage.reclaim(out)
        self.assertGreater(preview['reclaimable_file_bytes'], 0)
        self.assertEqual(before, {str(p.relative_to(out)): p.read_bytes() for p in out.rglob('*') if p.is_file() and p.name != '.xr-build.lock'})
        storage.reclaim(out, apply=True)
        for name, data in before.items():
            if name.startswith(('cargo-target/', 'sysroot/')) or name == 'build-manifest.json':
                continue
            self.assertEqual((out / name).read_bytes(), data)
        self.assertFalse((out / 'sysroot').exists())
        self.assertFalse((out / 'cargo-target').exists())

    def test_live_lease_and_pin_prevent_reclamation(self):
        out = self.output()
        with storage.lease(out):
            with self.assertRaisesRegex(ValueError, 'in use'):
                storage.reclaim(out, apply=True)
        (out / '.xr-keep').touch()
        with self.assertRaisesRegex(ValueError, 'pinned'):
            storage.reclaim(out, apply=True)
        self.assertTrue((out / 'sysroot').exists())

    def test_generated_symlink_and_nested_checkout_abort_before_deletion(self):
        out = self.output()
        (out / 'component-build').symlink_to(out / 'sources', target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            storage.reclaim(out, apply=True)
        self.assertTrue((out / 'cargo-target').exists())
        (out / 'component-build').unlink()
        (out / 'sysroot/.git').write_text('gitdir: elsewhere')
        with self.assertRaisesRegex(ValueError, 'source checkout'):
            storage.reclaim(out, apply=True)
        self.assertTrue((out / 'cargo-target').exists())

    def test_nested_symlink_does_not_delete_external_source(self):
        out = self.output()
        external = self.root / 'external-source'
        external.mkdir()
        (external / 'code.c').write_text('source')
        (out / 'cargo-target/link').symlink_to(external, target_is_directory=True)
        storage.reclaim(out, apply=True)
        self.assertEqual((external / 'code.c').read_text(), 'source')

    def test_retention_and_unknown_outputs(self):
        out = self.output()
        manifest = json.loads((out / 'build-manifest.json').read_text())
        manifest['storage']['updated_at'] = time.time()
        (out / 'build-manifest.json').write_text(json.dumps(manifest))
        self.assertFalse(storage.reclaim(out, apply=True)['eligible'])
        del manifest['storage']
        (out / 'build-manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'not registered'):
            storage.reclaim(out, apply=True, older_than_days=0)

    def test_manifest_writes_preserve_registration_and_finish_state(self):
        out = self.output()
        guard = storage.Guard(out, dict(reserve_gib=0, working_gib=0))
        guard.acquire()
        self.addCleanup(guard.close)
        guard.bind(out / 'build-manifest.json')
        with patch.object(components, 'space_guard', guard):
            components.write(out / 'build-manifest.json', {'completed': ['example']})
        guard.finish()
        saved = json.loads((out / 'build-manifest.json').read_text())
        self.assertEqual(saved['storage']['state'], 'complete')
        self.assertEqual(saved['completed'], ['example'])

    def test_nested_helper_inherits_the_monitored_group(self):
        guard = storage.Guard(self.root / 'out', dict(reserve_gib=0, working_gib=0))
        script = ('import os,sys;sys.path.insert(0,sys.argv[1]);from storage import Guard;'
                  'g=Guard(sys.argv[2],dict(reserve_gib=0,working_gib=0));'
                  'print(os.getpgrp(),flush=True);'
                  'g.run([sys.executable,"-c","import os;print(os.getpgrp())"])')
        result = guard.run([sys.executable, '-c', script,
                            str(Path(storage.__file__).parent), str(self.root / 'out')],
                           stdout=subprocess.PIPE, text=True)
        groups = result.stdout.split()
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0], groups[1])

    def test_supervisor_cli_accepts_options_before_command_separator(self):
        policy = self.root / 'policy.json'
        policy.write_text(json.dumps(dict(schema=1, reserve_gib=0, working_gib=0)))
        result = subprocess.run([sys.executable, storage.__file__, 'supervise',
                                 '--output', str(self.root / 'new'), '--working-gib', '0',
                                 '--', sys.executable, '-c', 'print("supervised")'],
                                env={**os.environ, 'XR_STORAGE_POLICY': str(policy)},
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'supervised')

    def test_pressure_stops_the_command_and_its_child(self):
        guard = storage.Guard(self.root / 'out', dict(reserve_gib=0, working_gib=0))
        pidfile = self.root / 'child.pid'
        script = ('import subprocess,sys,time; from pathlib import Path; '
                  'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]); '
                  'Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(60)')
        with patch.object(guard, 'check', side_effect=[None, ValueError('disk reserve reached')]):
            with self.assertRaisesRegex(ValueError, 'disk reserve reached'):
                guard.run([sys.executable, '-c', script, str(pidfile)])
        child = Path('/proc') / pidfile.read_text() / 'stat'
        if child.exists():
            self.assertEqual(child.read_text().split(') ', 1)[1].split()[0], 'Z')


if __name__ == '__main__':
    unittest.main()
