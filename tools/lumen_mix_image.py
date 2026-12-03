#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install the signed Lumen MIX package closure into a fresh offline ARM64 system root."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from lumen_profiles import resolve

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            sha.update(block)
    return sha.hexdigest()


def container(stage, runtime, args, mounts=(), **options):
    command = ['docker', 'run', '--rm', '--network', 'none', '--read-only',
               '--mount', f'type=bind,source={stage},target=/target']
    for source, target in mounts:
        command.extend(['--mount', f'type=bind,source={source},target={target},readonly'])
    subprocess.run([*command, '-i', runtime, *args], check=True, **options)


def install(base, base_sha256, archives, stage, runtime, extra):
    if digest(base) != base_sha256:
        raise ValueError('Prepared ARM64 base digest differs from the supplied lock')
    if stage.exists() and any(stage.iterdir()):
        raise ValueError('Assembly requires a fresh, empty build directory')
    stage.mkdir(exist_ok=True, parents=True)
    profile, profile_sha = resolve(ROOT / 'profiles', 'lumen-board-mix')
    packages = list(dict.fromkeys([*profile['packages'], 'xr-dsh-runtime', *extra]))
    mounts = []
    source_lines = []
    receipts = []
    if len(archives) != 1:
        raise ValueError('Supply the complete signed MIX archive')
    for index, archive in enumerate(archives):
        repo = Path(archive['repository']).resolve(strict=True)
        key = Path(archive['keyring']).resolve(strict=True)
        if digest(key) != archive['keyring_sha256']:
            raise ValueError('Repository trust anchor differs from the release lock')
        release = repo / 'dists/lumen/InRelease'
        if digest(release) != archive['inrelease_sha256']:
            raise ValueError('Signed release differs from the release lock')
        subprocess.run(['gpgv', '--keyring', key, release], check=True)
        snapshot = repo / 'repo.lock.json'
        subprocess.run(['gpgv', '--keyring', key, repo / 'repo.lock.json.asc', snapshot], check=True)
        manifest = json.loads(snapshot.read_text())
        if (manifest.get('component_lock_sha256') != digest(ROOT / 'components.lock.json')
                or manifest.get('recipes_sha256') != digest(ROOT / 'build-recipes.json')
                or manifest.get('release_sha256') != digest(release.with_name('Release'))):
            raise ValueError('Signed archive uses a different component lock or release')
        name = f'archive-{index}'
        mountpoint = '/run/image-builder/' + name
        keypoint = '/run/image-builder/' + name + '.gpg'
        mounts += [(repo, '/target' + mountpoint), (key, '/target' + keypoint)]
        layers = archive['layers']
        if not layers or any(layer not in ('base', 'core', 'mix', 'board-mix') for layer in layers):
            raise ValueError('Invalid MIX archive layer')
        source_lines.append(f'deb [signed-by={keypoint}] file:{mountpoint} lumen ' + ' '.join(layers))
        receipts.append(dict({k: archive[k] for k in ('keyring_sha256', 'inrelease_sha256', 'layers')},
                             snapshot_sha256=digest(snapshot)))
    if not archives:
        raise ValueError('Supply the signed xros-apt archive')
    with subprocess.Popen(['zstd', '-qdc', base], stdout=subprocess.PIPE) as unpack:
        container(stage, runtime, ['tar', '--warning=no-unknown-keyword', '-xpf', '-', '-C', '/target'],
                  stdin=unpack.stdout)
        if unpack.wait() != 0:
            raise ValueError('Could not read the verified base')
    # APT and dpkg run as ARM64 processes in this chroot (binfmt on a cross host).
    # The container can only write the new root. No block devices are exposed.
    container(stage, runtime, ['sh', '-eu', '-c', '''
        mkdir -p /target/run/image-builder /target/dev /target/tmp
        chmod 1777 /target/tmp
        mkdir -p /target/var/cache/apt/archives/partial /target/var/lib/apt/lists/partial
        cat > /target/run/image-builder/repositories.list
        test ! -e /target/usr/sbin/policy-rc.d
        printf '#!/bin/sh\\nexit 101\\n' > /target/usr/sbin/policy-rc.d
        chmod 755 /target/usr/sbin/policy-rc.d
    '''], input=('\n'.join(source_lines) + '\n').encode())
    devices = [(Path('/dev') / n, '/target/dev/' + n) for n in ('null', 'zero', 'urandom')]
    # Some upstream ISO files contain mirrors. These explicit locations apply to
    # both invocations; --network none independently enforces offline assembly.
    apt = ['apt-get', '-o', 'Dir::Etc::sourcelist=/run/image-builder/repositories.list',
           '-o', 'Dir::Etc::sourceparts=-', '-o', 'APT::Sandbox::User=root',
           '-o', 'Acquire::Languages=none', '-o', 'Dpkg::Use-Pty=0']
    guest = ['chroot', '/target', '/usr/bin/env', 'DEBIAN_FRONTEND=noninteractive', 'LC_ALL=C']
    # Previously assembled compact roots carry mawk's selected alternative
    # without its public link. Package maintainer scripts call awk during unpack.
    container(stage, runtime, [*guest, 'sh', '-eu', '-c', '''
        if ! command -v awk >/dev/null; then
            test -x /etc/alternatives/awk
            ln -s /etc/alternatives/awk /usr/bin/awk
        fi
    '''], devices)
    container(stage, runtime, [*guest, *apt, 'update'], mounts + devices)
    # WPS's vendor postinst invokes hexdump and xdg-icon-resource before it registers its entries.
    if 'wps-office' in packages:
        container(stage, runtime, [*guest, *apt, '-y', '--no-install-recommends', 'install',
                  'bsdextrautils', 'xdg-utils'], mounts + devices)
    container(stage, runtime, [*guest, *apt, '-y', '--no-install-recommends', 'install', *packages],
              mounts + devices)
    container(stage, runtime, [*guest, *apt, 'check'], mounts + devices)
    container(stage, runtime, ['chroot', '/target', 'sh', '-eu', '-c', '''
        install -d /usr/share/keyrings /media/xros-apt /etc/apt/sources.list.d
        install -m644 /run/image-builder/archive-0.gpg /usr/share/keyrings/xros-appliance.gpg
        cat > /etc/apt/sources.list.d/xros-apt.sources
    '''], mounts, input=('Types: deb\nURIs: file:/media/xros-apt\nSuites: lumen\nComponents: '
        + ' '.join(archives[0]['layers']) + '\nArchitectures: arm64\n'
        + 'Signed-By: /usr/share/keyrings/xros-appliance.gpg\n').encode())
    container(stage, runtime, [*guest, 'sh', '-eu', '-c', '''
        test -z "$(dpkg --audit)"
        test "$(dpkg --print-architecture)" = arm64
        if ! getent passwd mix >/dev/null; then
            useradd --uid 1000 --user-group --create-home --home-dir /var/lib/xr-session --shell /bin/bash mix
        fi
        test "$(id -u mix)" = 1000
        for group in video render input audio; do
            getent group "$group" >/dev/null || groupadd --system "$group"
            usermod -a -G "$group" mix
        done
        install -d -o mix -g mix -m 0700 /var/lib/xr-session
        ldconfig
        systemctl --root=/ mask display-manager.service
        systemctl --root=/ set-default multi-user.target
        systemctl --root=/ enable xr-lumen-session.service
        systemctl --root=/ --global enable xr-settingsd.socket
        install -d /etc/systemd/user/default.target.wants
        ln -sfn /usr/lib/systemd/user/xr-cognitive.target /etc/systemd/user/default.target.wants/xr-cognitive.target
        rm -f /usr/sbin/policy-rc.d
        mkdir -p /etc/xr/lumen
    '''], devices)
    status = (stage / 'var/lib/dpkg/status').read_text()
    installed = []
    for block in status.strip().split('\n\n'):
        fields = dict(line.split(': ', 1) for line in block.splitlines()
                      if line and not line.startswith(' ') and ': ' in line)
        if fields.get('Status') == 'install ok installed':
            installed.append({k.lower(): fields[k] for k in ('Package', 'Version', 'Architecture')})
    return {'schema': 1, 'profile': 'lumen-board-mix', 'profile_sha256': profile_sha,
            'component_lock_sha256': digest(ROOT / 'components.lock.json'),
            'base_sha256': base_sha256, 'archives': receipts,
            'packages': sorted(installed, key=lambda item: item['package']),
            'hardware_cold_boot_observed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--base-sha256', required=True)
    parser.add_argument('--archives', type=Path, required=True)
    parser.add_argument('--stage', type=Path, required=True)
    parser.add_argument('--runtime', default='debian:stable')
    parser.add_argument('--extra-package', action='append', default=[])
    args = parser.parse_args()
    build = Path(os.environ['LUMEN_BUILD_ROOT']).resolve(strict=True)
    stage = args.stage.resolve()
    if stage == build or build not in stage.parents or args.stage.is_symlink():
        parser.error('Choose a new system root below LUMEN_BUILD_ROOT')
    result = install(args.base, args.base_sha256, json.loads(args.archives.read_text()),
                     stage, args.runtime, args.extra_package)
    with tempfile.NamedTemporaryFile(mode='w', dir=stage.parent, delete=False) as manifest:
        json.dump(result, manifest, indent=2)
        manifest.write('\n')
    Path(manifest.name).chmod(0o644)
    Path(manifest.name).replace(stage.parent / 'installation.json')


if __name__ == '__main__':
    main()
