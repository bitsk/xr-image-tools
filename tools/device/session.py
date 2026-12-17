#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run HyperSpace as a scene in an already selected native OpenXR runtime.

This owns only the scene and its private desktop components. It never starts
a compositor runtime, hardware capture, radio, tracking producer or audio core.
"""
import argparse
import ast
import ctypes
import json
import os
import re
from pathlib import Path
import shutil
import shlex
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import uuid


STOP = False


def request_stop(_number, _frame):
    global STOP
    STOP = True


def atomic(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(path)


def birth(pid):
    try:
        return (Path('/proc') / str(pid) / 'stat').read_text().rsplit(') ', 1)[1].split()[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


def command(argv, environment, timeout=3):
    result = subprocess.run(argv, env=environment, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError('Command failed: ' + argv[0] + ': ' + result.stderr.strip())
    return result.stdout.strip()


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', type=Path, default=Path('/usr'))
    parser.add_argument('--environment', type=Path)
    parser.add_argument('--state-directory', type=Path)
    parser.add_argument('--wireless-stream-hmd', action='store_true')
    parser.add_argument('--seconds', type=int, default=0)
    parser.add_argument('--view-scale', type=float, default=1.0,
                        help='Eye render size scale passed to Shell (0.1..1.0)')
    parser.add_argument('--debug-input', action='store_true')
    parser.add_argument('--validation', action='store_true')
    parser.add_argument('--no-xwayland', action='store_true')
    parser.add_argument('--no-ime', action='store_true')
    parser.add_argument('--ui-anchor', choices=('stage', 'head'), default='stage')
    parser.add_argument('--launch-application', metavar='ID')
    parser.add_argument('--inside-private-bus', type=Path, help=argparse.SUPPRESS)
    opts = parser.parse_args()
    if opts.wireless_stream_hmd and opts.environment:
        parser.error('wireless sessions select their panorama through Aether')
    if opts.seconds < 0:
        parser.error('--seconds must be nonnegative')
    if not 0.1 <= opts.view_scale <= 1.0:
        parser.error('--view-scale must be in 0.1..1.0')
    return opts


def launch_application(application):
    address = os.environ.get('XR_SCENE_APPLICATION_SOCKET')
    if not address:
        raise RuntimeError('Start this application from the XR desktop library')
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
        client.settimeout(15)
        client.connect(address)
        client.sendall(application.encode('ascii'))
        result = json.loads(client.recv(4096))
    if not result['started']:
        raise RuntimeError(result['error'])
    return 0


class Applications:
    def __init__(self, private, run, environment):
        self.directory = private / 'foreground'
        self.directory.mkdir(mode=0o700)
        self.run = run
        self.environment = environment
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.address = str(self.directory / 'launch.sock')
        self.listener.bind(self.address)
        self.listener.listen(4)
        self.listener.setblocking(False)
        self.pending = None
        self.process = None

    def reply(self, client, **result):
        try:
            client.sendall(json.dumps(result).encode())
        except OSError:
            pass
        finally:
            client.close()

    def accept(self):
        try:
            client, _ = self.listener.accept()
        except BlockingIOError:
            return
        try:
            client.settimeout(.1)
            identifier = client.recv(65).decode('ascii')
            if not re.fullmatch('[a-z][a-z0-9-]{0,63}', identifier):
                raise ValueError('Invalid XR application ID')
            if self.pending or self.process or (self.directory / 'released').exists():
                raise RuntimeError('An XR application is already switching or running')
            definition = Path('/usr/share/xr/applications') / (identifier + '.json')
            info = definition.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError('Expected an installed root-owned application descriptor')
            spec = json.loads(definition.read_text())
            argv = spec.get('argv')
            if (spec.get('schema') != 1 or not isinstance(argv, list) or not argv or
                    not all(isinstance(arg, str) for arg in argv) or not Path(argv[0]).is_absolute()):
                raise ValueError('Invalid installed XR application descriptor')
            environment = dict(self.environment)
            icd = environment.pop('XR_SCENE_APPLICATION_ICD', None)
            if not icd or not Path(icd).is_file() or not environment.get('DISPLAY'):
                raise RuntimeError('Native scene lacks an X11 display or application Vulkan ICD')
            recenter = self.directory / 'recenter'
            recenter.unlink(missing_ok=True)
            environment.update(VK_DRIVER_FILES=icd, VK_ICD_FILENAMES=icd, XR_APPLICATION_ID=identifier,
                               XR_APPLICATION_RECENTER_FILE=str(recenter))
            (self.directory / 'yield').touch()
            self.pending = (client, identifier, argv, environment, time.monotonic() + 10)
        except (ValueError, OSError, RuntimeError) as error:
            self.reply(client, started=False, error=str(error))

    def tick(self, record):
        if self.process and self.process.poll() is not None:
            record('application-exit', pid=self.process.pid, status=self.process.returncode)
            self.process = None
            (self.directory / 'yield').unlink(missing_ok=True)
        if self.pending:
            client, identifier, argv, environment, deadline = self.pending
            if (self.directory / 'released').is_file():
                self.pending = None
                try:
                    with (self.run / (identifier + '.log')).open('ab') as log:
                        # The application is a regular login user. Do not carry
                        # the native desktop's ambient display capabilities.
                        self.process = subprocess.Popen(
                            ['setpriv', '--inh-caps=-all', '--ambient-caps=-all', '--', *argv],
                            env=environment, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, process_group=0)
                except OSError as error:
                    (self.directory / 'yield').unlink(missing_ok=True)
                    self.reply(client, started=False, error=str(error))
                else:
                    record('application-start', application=identifier, pid=self.process.pid)
                    self.reply(client, started=True, pid=self.process.pid)
            elif time.monotonic() >= deadline:
                self.pending = None
                (self.directory / 'yield').unlink(missing_ok=True)
                self.reply(client, started=False, error='XR desktop did not release the headset')
        self.accept()

    def close(self):
        self.listener.close()
        if self.pending:
            self.reply(self.pending[0], started=False, error='XR desktop is stopping')
        if self.process and self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
                self.process.wait(timeout=5)
            except ProcessLookupError:
                self.process.wait()
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()
                return False
        return True


class Scene:
    def __init__(self, opts, private, run, original):
        self.opts, self.private, self.run, self.original = opts, private, run, original
        self.processes, self.logs, self.records = {}, {}, {}
        self.events = run / 'lifecycle.jsonl'
        self.result = {'schema': 1, 'kind': 'native-openxr-scene', 'ready': False,
                       'ui_anchor_mode': opts.ui_anchor, 'view_scale': opts.view_scale,
                       'runtime_started': False, 'hardware_producer_started': False,
                       'audio_core_started': False, 'errors': [], 'children': {}}
        self.stopping = False
        self.applications = None

    def record(self, event, **values):
        row = {'event': event, 'monotonic_ns': time.monotonic_ns(), **values}
        line = json.dumps(row, ensure_ascii=False)
        with self.events.open('a') as stream:
            stream.write(line + '\n')
        print('XR_SHELL_SESSION ' + line, flush=True)

    def record_bus(self, stage, environment, bus_id=None, query=True):
        path = self.private / 'runtime/bus'
        row = {'stage': stage, 'address': environment.get('DBUS_SESSION_BUS_ADDRESS'),
               'xdg_runtime_dir': environment.get('XDG_RUNTIME_DIR'),
               'socket_path': str(path), 'socket_exists': False}
        try:
            info = path.lstat()
            row.update(socket_exists=True, socket_is_socket=stat.S_ISSOCK(info.st_mode), socket_uid=info.st_uid,
                       socket_inode=info.st_ino)
        except OSError as error:
            row['socket_error'] = str(error)
        pid_file = self.private / 'dbus-daemon.pid'
        try:
            pid = int(pid_file.read_text().strip())
            row.update(daemon_pid=pid, daemon_birth=birth(pid))
        except (OSError, ValueError) as error:
            row['daemon_identity_error'] = str(error)
        if query and bus_id is None:
            try:
                bus_id = command(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.DBus',
                                  '--object-path', '/org/freedesktop/DBus', '--method',
                                  'org.freedesktop.DBus.GetId'], environment)
            except Exception as error:
                row['get_id_error'] = str(error)
        row['get_id'] = bus_id
        self.result.setdefault('private_bus_observations', []).append(row)
        self.record('private-bus', **row)

    def start(self, role, argv, environment):
        if environment.get('XR_DIAGNOSTIC_LOGS') == '1':
            sys.path.insert(0, str(self.opts.prefix / 'lib/xr/diagnostics'))
            from log_pipe import open_log
            log = open_log(self.run / (role + '.log'), env=environment)
        else:
            log = open(os.devnull, 'wb')
        self.logs[role] = log
        process = subprocess.Popen([str(p) for p in argv], env=environment,
                                   stdout=log, stderr=subprocess.STDOUT)
        self.processes[role] = process
        row = {'pid': process.pid, 'birth': birth(process.pid), 'argv': [str(p) for p in argv]}
        self.records[role] = row
        self.result['children'][role] = dict(row)
        atomic(self.run / 'children.json', self.records)
        self.record('child-start', role=role, **row)
        return process

    def wait_socket(self, path, role):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if STOP:
                raise InterruptedError('stop requested during startup')
            process = self.processes[role]
            if process.poll() is not None:
                raise RuntimeError(role + ' exited before socket readiness')
            if path.exists() and stat.S_ISSOCK(path.stat().st_mode):
                return
            time.sleep(.1)
        raise RuntimeError(role + ' socket readiness timed out')

    def component_environment(self):
        private = self.private
        for name in ('runtime', 'config', 'state', 'cache', 'data'):
            (private / name).mkdir(mode=0o700, exist_ok=name == 'runtime')
        # Keep approved WPS first-run settings across XR sessions without
        # changing the maintenance desktop's Office configuration.
        app_config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'xr-applications/Kingsoft'
        app_config.mkdir(mode=0o700, parents=True, exist_ok=True)
        (private / 'config/Kingsoft').symlink_to(app_config, target_is_directory=True)
        desktop = app_config.parent.parent / 'xr'
        desktop.mkdir(mode=0o700, parents=True, exist_ok=True)
        (private / 'config/xr').symlink_to(desktop, target_is_directory=True)
        # Keep the private desktop's file associations separate from the host.
        if (desktop / 'mimeapps.list').is_file():
            (private / 'config/mimeapps.list').write_bytes((desktop / 'mimeapps.list').read_bytes())
        env = dict(os.environ)
        preferences = env.get('XR_SYSTEM_UI_PREFERENCES_FILE') or str(
            Path(env.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'xr-system-ui/preferences.json')
        env.update({
            'PATH': str(self.opts.prefix / 'bin') + ':' + env.get('PATH', '/usr/bin:/bin'),
            'DISPLAY': '', 'XAUTHORITY': '', 'SESSION_MANAGER': '', 'DESKTOP_STARTUP_ID': '',
            'XDG_RUNTIME_DIR': str(private / 'runtime'), 'XDG_CONFIG_HOME': str(private / 'config'),
            'XDG_STATE_HOME': str(private / 'state'), 'XDG_CACHE_HOME': str(private / 'cache'),
            'XDG_DATA_HOME': str(private / 'data'), 'XDG_CURRENT_DESKTOP': 'XROS:UKUI',
            'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'xr-wayland-0',
            'GDK_BACKEND': 'wayland', 'QT_QPA_PLATFORM': 'wayland', 'GTK_CSD': '0',
            'QT_WAYLAND_SHELL_INTEGRATION': 'xdg-shell', 'QT_QUICK_BACKEND': 'software',
            'GSK_RENDERER': 'cairo',
            'GTK_IM_MODULE': 'wayland', 'QT_IM_MODULE': '', 'XMODIFIERS': '',
            'PIPEWIRE_RUNTIME_DIR': str(self.original),
            'PIPEWIRE_REMOTE': os.environ.get('PIPEWIRE_REMOTE', 'pipewire-0'),
            'PULSE_SERVER': os.environ.get('PULSE_SERVER', 'unix:' + str(self.original / 'pulse/native')),
            'PULSE_RUNTIME_PATH': str(self.original / 'pulse'),
            'XR_SYSTEM_UI_ISOLATED_BUS': '1',
            'XR_SYSTEM_UI_PREFERENCES_FILE': preferences,
        })
        if env.get('XR_DIAGNOSTIC_LOGS') != '1':
            env['RUST_LOG'] = 'off'
        pulse = private / 'config/pulse'
        pulse.mkdir()
        (pulse / 'client.conf').write_text('autospawn = no\n')
        env['PULSE_CLIENTCONFIG'] = str(pulse / 'client.conf')
        # Only the private bus activation environment changes, never systemd --user.
        keys = ['DBUS_SESSION_BUS_ADDRESS', 'PATH', 'DISPLAY', 'XAUTHORITY', 'SESSION_MANAGER', 'DESKTOP_STARTUP_ID',
                'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME',
                'XDG_DATA_HOME', 'XDG_CURRENT_DESKTOP', 'XDG_SESSION_TYPE', 'WAYLAND_DISPLAY',
                'GDK_BACKEND', 'QT_QPA_PLATFORM', 'QT_WAYLAND_SHELL_INTEGRATION', 'QT_QUICK_BACKEND', 'GSK_RENDERER', 'GTK_CSD', 'GTK_IM_MODULE', 'QT_IM_MODULE',
                'XMODIFIERS', 'PULSE_SERVER', 'PULSE_RUNTIME_PATH', 'PULSE_CLIENTCONFIG',
                'PIPEWIRE_RUNTIME_DIR', 'PIPEWIRE_REMOTE', 'XR_SYSTEM_UI_ISOLATED_BUS',
                'XR_SYSTEM_UI_PREFERENCES_FILE']
        keys.extend(key for key in ('PULSE_SINK', 'PULSE_SOURCE') if key in env)
        self.record_bus('component-env-before', env)
        try:
            command(['dbus-update-activation-environment', *[key + '=' + env[key] for key in keys]], env)
        finally:
            self.record_bus('component-env-after', env)
        return env

    def start_ime(self, env):
        profile = self.private / 'config/fcitx5'
        profile.mkdir()
        (profile / 'profile').write_text(
            '[Groups/0]\nName=XR\nDefault Layout=us\nDefaultIM=pinyin\n'
            '[Groups/0/Items/0]\nName=keyboard-us\nLayout=\n'
            '[Groups/0/Items/1]\nName=pinyin\nLayout=\n[GroupOrder]\n0=XR\n')
        if not Path('/usr/share/fcitx5/inputmethod/pinyin.conf').is_file():
            raise RuntimeError('Fcitx pinyin input method is unavailable; use --no-ime explicitly if desired')
        self.start('ime', ['fcitx5', '--replace', '-D'], env)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if STOP:
                raise InterruptedError('stop requested during IME startup')
            if self.processes['ime'].poll() is not None:
                raise RuntimeError('Fcitx exited during startup')
            try:
                base = ['gdbus', 'call', '--session', '--dest', 'org.fcitx.Fcitx5',
                        '--object-path', '/controller', '--method']
                group = command(base + ['org.fcitx.Fcitx.Controller1.CurrentInputMethodGroup'], env, 1)
                info = command(base + ['org.fcitx.Fcitx.Controller1.InputMethodGroupInfo', 'XR'], env, 1)
                parsed = ast.literal_eval(info)
                if (ast.literal_eval(group) == ('XR',) and parsed[0] == 'us'
                        and {'keyboard-us', 'pinyin'} <= {item[0] for item in parsed[1]}):
                    (self.run / 'ime-group-info.txt').write_text(group + '\n' + info + '\n')
                    self.result['ime_group_verified'] = True
                    self.result['ime_preedit_verified'] = False
                    return
            except (RuntimeError, subprocess.TimeoutExpired, ValueError, SyntaxError):
                pass
            time.sleep(.1)
        raise RuntimeError('Fcitx did not load the actual XR input-method group')

    def wait_scenes(self, shell_socket, environment):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if STOP:
                raise InterruptedError('stop requested during scene startup')
            for role, process in self.processes.items():
                if process.poll() is not None:
                    raise RuntimeError(role + ' exited before scene readiness')
            snapshot = json.loads(command([str(self.opts.prefix / 'bin/xr-shellctl'),
                                           '--socket', str(shell_socket)], environment, 2))
            ready = {row['endpoint'] for row in snapshot['payload']['components']
                     if row['role'] == 'shell_chrome' and row['node_count'] > 0}
            if {'dock', 'system_ui'} <= ready:
                atomic(self.run / 'startup-snapshot.json', snapshot)
                return
            time.sleep(.1)
        raise RuntimeError('Dock and System UI did not publish their actual Shell scenes')

    def execute(self):
        shell_socket = (self.private / 'runtime' if self.opts.wireless_stream_hmd else self.original) / 'xr-desktop/shell.sock'
        if shell_socket.exists():
            raise RuntimeError('An existing Shell socket is present; its owner must stop first')
        runtime = os.environ.get('XR_RUNTIME_JSON')
        if not runtime or not Path(runtime).is_file():
            raise RuntimeError('Select the existing native OpenXR runtime with XR_RUNTIME_JSON')
        try:
            loader = ctypes.CDLL('libopenxr_loader.so.1')
            getattr(loader, 'xrGetInstanceProcAddr')
        except (OSError, AttributeError) as error:
            raise RuntimeError('Native OpenXR loader libopenxr_loader.so.1 is unavailable: '
                               + str(error) + '. Install the target system loader or provide '
                               'the verified native loader in the session LD_LIBRARY_PATH') from error
        self.result['openxr_loader_mappings'] = sorted({row.split()[-1] for row in
            Path('/proc/self/maps').read_text().splitlines() if 'libopenxr_loader' in row})
        for name in ('xr-shell', 'xr-shellctl', 'xr-window-server', 'xr-dock', 'xr-system-ui'):
            binary = self.opts.prefix / 'bin' / name
            if not binary.is_file() or not os.access(binary, os.X_OK):
                raise RuntimeError('Missing component: ' + str(binary))
        environment = self.opts.environment or self.opts.prefix / 'share/xr/environments/qingkong/environment.json'
        if not environment.is_file():
            raise RuntimeError('Missing environment descriptor: ' + str(environment))
        self.result['environment'] = {'path': str(environment)}
        captures = self.run / 'captures'
        captures.mkdir()
        component_env = self.component_environment()
        # Native runtime selection and the original XDG_RUNTIME_DIR are inherited
        # unchanged by Shell. It connects to the already running hardware runtime.
        shell_env = dict(os.environ)
        shell_env['XDG_RUNTIME_DIR'] = str(self.original)
        if self.opts.wireless_stream_hmd:
            shell_env['XDG_DATA_DIRS'] = str(self.opts.prefix/'share') + ':' + shell_env.get(
                'XDG_DATA_DIRS', '/usr/local/share:/usr/share')
            component_env['XDG_DATA_DIRS'] = shell_env['XDG_DATA_DIRS']
            shell_env['XR_SPATIAL_ART_DIR'] = str(self.opts.prefix/'share/xr/art/qingkong')
        if shell_env.get('XR_SCENE_APPLICATION_ICD'):
            application_env = shell_env.copy()
            for key in ('PULSE_SERVER', 'PULSE_RUNTIME_PATH', 'PULSE_CLIENTCONFIG',
                        'PULSE_SINK', 'PIPEWIRE_RUNTIME_DIR', 'PIPEWIRE_REMOTE'):
                if key in component_env:
                    application_env[key] = component_env[key]
            self.applications = Applications(self.private, self.run, application_env)
            shell_env['XR_SHELL_FOREGROUND_DIR'] = str(self.applications.directory)
            component_env['XR_SCENE_APPLICATION_SOCKET'] = self.applications.address
        if shell_env.get('XR_DIAGNOSTIC_LOGS') != '1':
            shell_env['RUST_LOG'] = 'off'
        argv = [self.opts.prefix / 'bin/xr-shell', '--components', '--component-socket', shell_socket,
                '--capture-dir', captures,
                '--ui-anchor', self.opts.ui_anchor, '--view-scale', str(self.opts.view_scale)]
        if self.opts.wireless_stream_hmd:
            argv.extend(['--wireless-stream-hmd', '--aether-environments',
                         self.opts.prefix / 'share/xr/environments'])
        else:
            argv.extend(['--environment', environment])
        if self.opts.debug_input:
            argv.append('--debug-input')
        if self.opts.validation:
            argv.append('--validation')
        self.start('shell', argv, shell_env)
        self.wait_socket(shell_socket, 'shell')
        self.result['shell_socket'] = str(shell_socket)
        argv = [self.opts.prefix / 'bin/xr-window-server', '--shell-socket', shell_socket,
                '--socket-name', 'xr-wayland-0']
        if not self.opts.no_xwayland:
            argv.append('--xwayland')
        self.start('window-server', argv, component_env)
        self.wait_socket(self.private / 'runtime/xr-wayland-0', 'window-server')
        if not self.opts.no_ime:
            self.start_ime(component_env)
        if self.opts.wireless_stream_hmd:
            self.start('settingsd', [self.opts.prefix/'bin/xr-settingsd', '--wm', shell_socket,
                       '--wivrn-bus', self.wivrn_bus], component_env)
            self.wait_socket(self.private/'runtime/xr-settings/control.sock', 'settingsd')
        self.start('dock', [self.opts.prefix / 'bin/xr-dock', '--socket', shell_socket], component_env)
        ui_state = self.private / 'runtime/system-ui-state.json'
        (self.run / 'system-ui-state.json').symlink_to(ui_state)
        self.start('system-ui', [self.opts.prefix / 'bin/xr-system-ui', 'run', '--socket', shell_socket,
                   '--state-file', ui_state, '--isolated-notifications',
                   *(['--wireless-stream-hmd'] if self.opts.wireless_stream_hmd else [])], component_env)
        self.wait_scenes(shell_socket, shell_env)
        self.result.update(ready=True, ever_ready=True, phase='running',
                           xr_runtime_json=runtime, component_runtime=str(self.private / 'runtime'),
                           pulse_server=component_env['PULSE_SERVER'],
                           children={role: dict(row) for role, row in self.records.items()})
        atomic(self.run / 'ready.json', self.result)
        self.record('ready', ready_file=str(self.run / 'ready.json'), shell_socket=str(shell_socket))
        deadline = time.monotonic() + self.opts.seconds if self.opts.seconds else None
        while not STOP and (deadline is None or time.monotonic() < deadline):
            if self.processes['shell'].poll() is not None:
                self.result['stop_reason'] = 'shell-exited'
                return
            for role, process in self.processes.items():
                if role == 'shell' or process.poll() is None:
                    continue
                # SessionEnding can let components finish just before Shell's
                # final GPU drain. Give the scene a bounded chance to finish.
                if process.returncode == 0:
                    limit = time.monotonic() + .5
                    while self.processes['shell'].poll() is None and time.monotonic() < limit:
                        time.sleep(.02)
                    if self.processes['shell'].poll() is not None:
                        self.result['stop_reason'] = 'shell-exited'
                        return
                raise RuntimeError(role + ' exited unexpectedly: ' + str(process.returncode))
            if self.applications:
                self.applications.tick(self.record)
            time.sleep(.1)
        self.result['stop_reason'] = 'signal' if STOP else 'duration'

    def stop(self):
        self.stopping = True
        self.result['ready'] = False
        self.result['phase'] = 'draining-shell'
        atomic(self.run / 'ready.json', self.result)
        if self.applications and not self.applications.close():
            self.result['errors'].append('Foreground XR application needed SIGKILL')
        shell = self.processes.get('shell')
        if shell is not None:
            if shell.poll() is None:
                shell.send_signal(signal.SIGTERM)
                self.record('shell-exit-requested', pid=shell.pid)
            try:
                shell.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.result['errors'].append('Shell did not finish its native XR/GPU shutdown')
                shell.kill()
                shell.wait(timeout=2)
            self.result['children']['shell']['exit'] = shell.returncode
            self.record('child-exit', role='shell', pid=shell.pid, status=shell.returncode)
            if shell.returncode:
                self.result['errors'].append('Shell exit ' + str(shell.returncode))
            summary = self.run / 'captures/summary.json'
            if summary.is_file():
                try:
                    self.result['shell_summary'] = json.loads(summary.read_text())
                    if not self.result['shell_summary'].get('cleanup', {}).get('resources_destroyed'):
                        self.result['errors'].append('Shell did not report GPU resource destruction')
                except (OSError, ValueError) as error:
                    self.result['errors'].append('Unreadable Shell summary: ' + str(error))
            elif self.result.get('ever_ready'):
                self.result['errors'].append('Shell summary is missing')
        # Only after Shell has ended its session and released its GPU do we
        # terminate remaining component children. Producer/runtime stay external.
        self.result['phase'] = 'draining-components'
        for role in ('system-ui', 'dock', 'settingsd', 'ime', 'window-server'):
            process = self.processes.get(role)
            if process is not None and process.poll() is None:
                process.terminate()
                self.record('component-exit-requested', role=role, pid=process.pid)
        deadline = time.monotonic() + 4
        for role in ('system-ui', 'dock', 'settingsd', 'ime', 'window-server'):
            process = self.processes.get(role)
            if process is None:
                continue
            try:
                process.wait(timeout=max(.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)
                self.result['errors'].append(role + ' needed SIGKILL')
            self.result['children'][role]['exit'] = process.returncode
            self.record('child-exit', role=role, pid=process.pid, status=process.returncode)
            if process.returncode:
                self.result['errors'].append(role + ' exit ' + str(process.returncode))
        for log in self.logs.values():
            log.close()
        self.record_bus('exit', os.environ, query=False)
        self.result['phase'] = 'stopped'
        self.result['exit'] = 0 if not self.result['errors'] else 1
        atomic(self.run / 'ready.json', self.result)
        atomic(self.run / 'summary.json', self.result)
        self.record('scene-stopped', status=self.result['exit'])
        return self.result['exit']


def inside(opts):
    run = opts.inside_private_bus.resolve()
    launch = json.loads((run / 'launch.json').read_text())
    private, original = Path(launch['private']), Path(launch['original_runtime'])
    if private.is_symlink() or private.stat().st_uid != os.getuid():
        raise RuntimeError('Unexpected private component directory')
    atomic(private / 'helper.json', {'pid': os.getpid(), 'birth': birth(os.getpid())})
    bus = os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')
    if not bus:
        raise RuntimeError('Private D-Bus address is missing')
    current_id = command(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.DBus',
                          '--object-path', '/org/freedesktop/DBus', '--method',
                          'org.freedesktop.DBus.GetId'], os.environ)
    if current_id == launch['original_bus_id']:
        raise RuntimeError('The component bus is not isolated')
    (private / 'session-bus-address').write_text(bus + '\n')
    scene = Scene(opts, private, run, original)
    if opts.wireless_stream_hmd:
        scene.wivrn_bus = launch['wivrn_bus']
    scene.record_bus('inside-GetId', os.environ, bus_id=current_id)
    status = 1
    try:
        scene.execute()
    except InterruptedError as error:
        scene.result['stop_reason'] = str(error)
    except Exception as error:
        scene.result['errors'].append(str(error))
        scene.record('scene-error', error=str(error))
    finally:
        status = scene.stop()
    return status


def outer(opts):
    if os.getuid() == 0:
        raise RuntimeError('Run the scene as the logged-in VR session user')
    original = Path(os.environ.get('XDG_RUNTIME_DIR', '/run/user/' + str(os.getuid()))).resolve()
    if not original.is_dir() or original.stat().st_uid != os.getuid():
        raise RuntimeError('An owned login runtime directory is required')
    state = opts.state_directory or Path.home() / '.local/state/xr-shell-session'
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    run = state / ('run-' + uuid.uuid4().hex[:12])
    run.mkdir(mode=0o700)
    (state / 'latest').write_text(str(run) + '\n')
    original_bus = ''
    wivrn_bus = None
    if opts.wireless_stream_hmd:
        wivrn_bus = os.environ.get('DBUS_SESSION_BUS_ADDRESS')
        if not wivrn_bus:
            from urllib.parse import quote
            if not (original / 'bus').is_socket():
                raise RuntimeError('WiVRn requires a login session bus')
            wivrn_bus = 'unix:path=' + quote(str(original / 'bus'))
    if wivrn_bus or os.environ.get('DBUS_SESSION_BUS_ADDRESS'):
        original_bus = command(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.DBus',
                                '--object-path', '/org/freedesktop/DBus', '--method',
                                'org.freedesktop.DBus.GetId'], os.environ)
    private = Path(tempfile.mkdtemp(prefix='xr-desktop-dev.', dir=original))
    os.chmod(private, 0o700)
    (private / 'runtime').mkdir(mode=0o700)
    bus_socket = private / 'runtime/bus'
    bus_wrapper = private / 'dbus-daemon-wrapper'
    bus_wrapper.write_text('#!/bin/sh\n'
        + 'printf \'%s\\n\' "$$" > ' + shlex.quote(str(private / 'dbus-daemon.pid')) + '\n'
        + 'exec /usr/bin/setpriv --inh-caps=-all --ambient-caps=-all /usr/bin/dbus-daemon --address=' + shlex.quote('unix:path=' + str(bus_socket))
        + ' "$@"' + (' 2>/dev/null' if os.environ.get('XR_DIAGNOSTIC_LOGS') != '1' else '') + '\n')
    bus_wrapper.chmod(0o700)
    atomic(run / 'launch.json', {'schema': 1, 'private': str(private),
           'wivrn_bus': wivrn_bus,
           'original_runtime': str(original), 'original_bus_id': original_bus,
           'private_bus_socket': str(bus_socket), 'private_bus_wrapper': str(bus_wrapper),
           'owner_pid': os.getpid(), 'owner_birth': birth(os.getpid()),
           'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
           'prefix': str(opts.prefix), 'xr_runtime_json': os.environ.get('XR_RUNTIME_JSON'),
           'native_environment': {key: os.environ[key] for key in (
               'XR_RUNTIME_JSON', 'VK_DRIVER_FILES', 'VK_ICD_FILENAMES', 'VK_LAYER_PATH',
               'VK_ADD_LAYER_PATH', 'VK_INSTANCE_LAYERS', 'LD_LIBRARY_PATH',
               'DISABLE_GAMESCOPE_WSI', 'DISABLE_VULKAN_FDM_INJECTION_LAYER') if key in os.environ},
           'environment': str(opts.environment) if opts.environment else None})
    launcher = Path(__file__).resolve()
    argv = ['dbus-run-session', '--dbus-daemon=' + str(bus_wrapper)]
    if opts.wireless_stream_hmd:
        argv.append('--config-file=' + str(launcher.with_name('wireless-session.conf')))
    argv.extend(['--', sys.executable, str(launcher), '--inside-private-bus', str(run), *sys.argv[1:]])
    child = subprocess.Popen(argv, start_new_session=True)
    print('XR_SHELL_SESSION_RUN=' + str(run), flush=True)
    forwarded = False
    deadline = None
    stop_requested = None
    forced = False
    while child.poll() is None:
        if STOP:
            if deadline is None:
                stop_requested = time.monotonic()
                deadline = stop_requested + 30
            helper = private / 'helper.json'
            if not forwarded and helper.is_file():
                identity = json.loads(helper.read_text())
                if birth(identity['pid']) == identity['birth']:
                    try:
                        os.kill(identity['pid'], signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    forwarded = True
            if time.monotonic() >= deadline:
                # This is a failed drain, never a successful scene exit. The
                # group was created by our unreaped child and contains no
                # external runtime or hardware producer.
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                forced = True
                break
        time.sleep(.05)
    child.wait(timeout=2)
    cleanup = Path(__file__).resolve().parent / 'cleanup-private-activation.py'
    if not cleanup.is_file():
        # The source checkout retains one canonical shared helper.
        cleanup = Path(__file__).resolve().parent.parent / 'common/cleanup-private-activation.py'
    cleanup_status = 1
    try:
        with (run / 'private-activation-cleanup.json').open('w') as log:
            cleaned = subprocess.run([sys.executable, str(cleanup), '--private', str(private),
                                      '--runtime-root', str(original)], stdout=log, timeout=16)
        cleanup_status = cleaned.returncode
    except subprocess.TimeoutExpired:
        (run / 'private-cleanup-error.txt').write_text('Private activation cleanup exceeded 16 seconds\n')
    status = child.returncode or (1 if cleanup_status or forced else 0)
    if cleanup_status == 0:
        shutil.rmtree(private)
    atomic(run / 'session-result.json', {'schema': 1, 'exit': status, 'helper_bus_exit': child.returncode,
           'forced_group_stop': forced, 'private_cleanup_exit': cleanup_status,
           'stop_elapsed_seconds': time.monotonic() - stop_requested if stop_requested else None,
           'private_directory_removed': not private.exists(), 'external_runtime_stopped': False,
           'external_tracking_stopped': False})
    print('XR_SHELL_SESSION_EXIT=' + str(status), flush=True)
    return status


def main():
    os.umask(0o077)
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    opts = arguments()
    opts.prefix = opts.prefix.resolve()
    if opts.environment:
        opts.environment = opts.environment.resolve()
    if opts.state_directory:
        opts.state_directory = opts.state_directory.resolve()
    try:
        if opts.launch_application:
            return launch_application(opts.launch_application)
        return inside(opts) if opts.inside_private_bus else outer(opts)
    except Exception as error:
        print('XR_SHELL_SESSION_ERROR=' + str(error), file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    sys.exit(main())
