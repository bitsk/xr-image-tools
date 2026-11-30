#!/usr/bin/python3
"""Connect the optional A081 inputs to the distribution's installed XR session."""
import grp
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def update_json(path, data, mode):
    body = json.dumps(data, indent=2) + '\n'
    if path.read_text() == body:
        return
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as tmp:
        tmp.write(body)
        os.fchmod(tmp.fileno(), mode)
    os.replace(tmp.name, path)


def configure():
    directory = Path('/etc/xr')
    hand_path = directory / 'hand-tracking.json'
    hands = json.loads(hand_path.read_text())
    calibration = Path('/opt/mix-alpha-xr/tracking/input-config/calibration.xml')
    hands.update(calibration=str(calibration), runtime_root='/opt/mix-alpha-xr/tracking/stock-runtime/qcom')
    update_json(hand_path, hands, 0o600)
    path = directory / 'session.json'
    profile = json.loads(path.read_text())
    assets = Path(hands['assets'])
    profile['hand_tracking'] = dict(enabled=(assets / 'assets.lock.json').is_file()
                                    and (assets / 'mgv-contract.json').is_file(),
                                    unit='xr-hand-tracking.service',
                                    camera_socket=hands['camera_socket'], state_socket=hands['state_socket'])
    output = Path('/var/lib/xr-device-io/passthrough.json')
    if calibration.is_file():
        output.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            candidate = Path(tmp) / 'calibration.json'
            try:
                subprocess.run(['xr-export-passthrough-calibration', '--calibration', calibration,
                                '--sensor-config', '/usr/share/xr/devices/a081/imx471-modes.json',
                                '--rig-convention', 'rig-to-camera', '--output', candidate], check=True)
            except subprocess.CalledProcessError:
                print('Optional passthrough disabled: unsupported factory camera calibration', file=sys.stderr)
                profile.pop('passthrough', None)
                output.unlink(missing_ok=True)
            else:
                os.chown(candidate, 0, grp.getgrnam('mix').gr_gid)
                candidate.chmod(0o640)
                os.replace(candidate, output)
                profile['passthrough'] = {'config': str(output)}
    else:
        profile.pop('passthrough', None)
        output.unlink(missing_ok=True)
    update_json(path, profile, 0o644)


if __name__ == '__main__':
    configure()
