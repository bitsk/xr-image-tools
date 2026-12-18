#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Assemble the native optical desktop from xr-build-components sources."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def run(*argv, **kwargs):
    subprocess.run(argv, check=True, **kwargs)


def output(*argv, **kwargs):
    return subprocess.check_output(argv, text=True, **kwargs).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('output', 'packages', 'sources'):
        parser.add_argument('--' + arg, type=Path, required=True)
    args = parser.parse_args()
    if output('dpkg', '--print-architecture') != 'amd64':
        parser.error('This package needs the native amd64 graphics toolchain')
    sources = args.sources
    root = sources / 'xr-image-tools'
    monado = sources / 'xr-monado'
    shared = Path(os.environ['LUMEN_BUILD_ROOT']).resolve()
    slot = shared / 'cmake-active/xr-monado'
    drivers = re.findall(r'^option(?:_with_deps)?\((XRT_BUILD_DRIVER_\w+) ',
                         (monado / 'CMakeLists.txt').read_text(), re.M)
    enabled = {'XRT_BUILD_DRIVER_XREAL_AIR', 'XRT_BUILD_DRIVER_RAYNEO'}
    options = ['-D' + key + ('=ON' if key in enabled else '=OFF') for key in drivers]
    run('cmake', '--fresh', '-G', 'Ninja', '-S', monado, '-B', slot,
        '-DCMAKE_BUILD_TYPE=Release', '-DBUILD_TESTING=OFF', '-DCMAKE_SKIP_RPATH=ON',
        '-DXRT_FEATURE_STEAMVR_PLUGIN=OFF', '-DXRT_HAVE_OPENCV=OFF', '-DXRT_HAVE_SDL2=OFF',
        '-DXRT_HAVE_XLIB=OFF', '-DXRT_HAVE_XCB=ON', '-DXRT_HAVE_WAYLAND_DIRECT=ON', *options)
    cache = (slot / 'CMakeCache.txt').read_text().splitlines()
    for flag in enabled | {'XRT_HAVE_XCB', 'XRT_HAVE_WAYLAND_DIRECT', 'XRT_HAVE_LIBUSB'}:
        if flag + ':BOOL=ON' not in cache:
            raise RuntimeError('Required graphics or HID feature unavailable: ' + flag)
    run('cmake', '--build', slot, '--target', 'vultra-direct', '--parallel',
        os.environ.get('CMAKE_BUILD_PARALLEL_LEVEL', '8'))

    package = args.output / 'openkylin-xr-companion-ar'
    prefix = package / 'usr/lib/openkylin-xr/ar'
    for path in (package / 'DEBIAN', package / 'usr/bin', prefix / 'lib', prefix / 'bin'):
        path.mkdir(parents=True, exist_ok=True)
    library = prefix / 'lib/libvultra-direct.so'
    shutil.copy2(slot / 'src/xrt/targets/vultra-direct/libvultra-direct.so', library)
    binaries = [library]
    target = Path(os.environ['CARGO_TARGET_DIR']) / os.environ.get('CARGO_BUILD_TARGET', '') / 'release'
    cargo = ['cargo']
    if os.environ.get('XR_CARGO_CONFIG'):
        cargo += ['--config', os.environ['XR_CARGO_CONFIG']]
    verifier = sources / 'vultra-compositor/vultra-backend-direct/verify-shaders.py'
    for repo, name in [('vultra-compositor', 'xr-shell-direct'), ('xr-dock', 'xr-dock'),
                       ('vultra-compositor', 'xr-shellctl'), ('xr-system-ui', 'xr-system-ui'),
                       ('xr-settings', 'xr-settings'), ('xr-wayland', 'xr-window-server')]:
        env = os.environ.copy()
        if name == 'xr-shell-direct':
            env['VULTRA_DIRECT_SHADER_INPUTS'] = output('python3', verifier, '--fingerprint')
        build = cargo
        if name == 'xr-window-server' and os.environ.get('XR_WAYLAND_CARGO_CONFIG'):
            build = ['cargo', '--config', os.environ['XR_WAYLAND_CARGO_CONFIG']]
        run(*build, 'build', '--release', '--offline', '--locked', '--bin', name,
            cwd=sources / repo, env=env)
        dest = prefix / 'bin' / name
        shutil.copy2(target / name, dest)
        binaries.append(dest)
    run('python3', verifier, prefix / 'bin/xr-shell-direct')
    for cover in (sources / 'xr-environments/environments').glob('*/cover.png'):
        directory = prefix / 'share/xr/environments' / cover.parent.name
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cover, directory)
    for script in ('xr-settingsd', 'xr_system_info.py', 'xr_experience.py', 'xr_lumen_bluetooth.py', 'xr_zhiwei.py', 'xr_zhiwei_host.py'):
        shutil.copy2(sources / 'xr-session-manager/bin' / script, prefix / 'bin')
    xr = prefix / 'share/xr'
    xr.mkdir(parents=True, exist_ok=True)
    lock = json.loads((root / 'components.lock.json').read_text())
    (xr / 'release.json').write_text(json.dumps(lock['release']))
    locked = lock['package_versions']
    members = {'xr-shell-direct': 'vultra-compositor', 'xr-protocols': 'xr-protocols',
               'hyperspace-wm': 'hyperspace-wm', 'xr-system-ui': 'xr-system-ui',
               'xr-settings': 'xr-settings', 'xr-dock': 'xr-dock', 'xr-lumen-session': 'xr-session-manager',
               'xr-window-server': 'xr-wayland', 'xr-environment-aether': 'xr-environments'}
    (xr / 'linked-components.json').write_text(json.dumps({k: locked[v]['version'] for k, v in members.items()}))
    entries = prefix / 'share/applications'
    entries.mkdir(parents=True, exist_ok=True)
    shutil.copy2(sources / 'xr-settings/share/xr-settings.desktop', entries)
    shutil.copytree(sources / 'xr-settings/share/skins',
                    prefix / 'share/icons/hicolor/256x256/apps', dirs_exist_ok=True)
    shutil.copy2(root / 'bin/xr-shell-ar', prefix / 'bin')
    notices = package / 'usr/share/doc/openkylin-xr-companion-ar'
    notices.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root / 'debian/copyright', notices)
    for repo in sources.iterdir():
        for file in ('LICENSE', 'LICENSE.md', 'debian/copyright'):
            if (repo / file).is_file():
                shutil.copy2(repo / file, notices / (repo.name + '-' + Path(file).name))
    shutil.copytree(monado / 'LICENSES', notices / 'monado-licenses', dirs_exist_ok=True)
    rules = package / 'usr/lib/udev/rules.d'
    rules.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root / 'data/70-xr-ar-glasses.rules', rules)
    entry = package / 'usr/bin/xr-shell-ar'
    entry.unlink(missing_ok=True)
    entry.symlink_to('../lib/openkylin-xr/ar/bin/xr-shell-ar')
    dependencies = output('dpkg-shlibdeps', '-O', *binaries, cwd=root).removeprefix('shlibs:Depends=')
    # Git hashes identify inputs but have no Debian upgrade order. Every
    # published lock advances the first-parent history of the builder.
    if output('git', 'rev-parse', '--is-shallow-repository', cwd=root) == 'true':
        raise RuntimeError('AR package numbering needs the full xr-image-tools history')
    build = output('git', 'rev-list', '--count', '--first-parent', 'HEAD', cwd=root)
    revision = output('git', 'rev-parse', '--short=12', 'HEAD', cwd=root)
    (package / 'DEBIAN/control').write_text(f'''Package: openkylin-xr-companion-ar
Version: 1.0.0~ar2+build{build}.git{revision}
Architecture: amd64
Maintainer: openKylin XR SIG <xr@lists.openkylin.top>
Depends: python3 (>= 3.10), python3-dbus, python3-gi, gir1.2-glib-2.0, {dependencies}
Recommends: xwayland
Description: openKylin XR optical desktop for USB-C DisplayPort glasses
 Runs Direct, Wayland, Dock, Control Center and Settings in the logged-in session.
''')
    run('dpkg-deb', '--root-owner-group', '--build', package, args.packages)


if __name__ == '__main__':
    main()
