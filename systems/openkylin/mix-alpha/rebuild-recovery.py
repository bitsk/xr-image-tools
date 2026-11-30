#!/usr/bin/env python3
"""Rebuild the A081 maintenance recovery from the original distribution recovery."""
import lzma
from pathlib import Path
import subprocess
import sys
import tempfile

original, output = map(Path, sys.argv[1:])
source = Path(__file__).resolve().parent

# Keep the original firmware, static libraries, board DT and Android header fields.
# Rebuild only the two maintained initramfs programs in the original newc order.
def ramdisk(archive):
    entries = bytearray()
    pos = 0
    replacements = {n.encode(): (source / n).read_bytes() for n in ('init', 'shutdown')}
    while True:
        if archive[pos:pos+6] != b'070701':
            raise ValueError('Invalid newc member')
        header = archive[pos:pos+110]
        size = int(header[54:62], 16)
        end = pos + 110 + int(header[94:102], 16)
        name = archive[pos+110:end-1]
        start = (end + 3) & ~3
        following = (start + size + 3) & ~3
        if name in replacements:
            content = replacements.pop(name)
            entries.extend(header[:54] + f'{len(content):08X}'.encode() + archive[pos+62:start])
            entries.extend(content)
            entries.extend(bytes(-len(entries) % 4))
        else:
            entries.extend(archive[pos:following])
        pos = following
        if name == b'TRAILER!!!':
            break
    if replacements:
        raise ValueError('Missing maintained ramdisk program')
    entries.extend(bytes(-len(entries) % 512))
    return lzma.compress(entries, check=lzma.CHECK_CRC32)

with tempfile.TemporaryDirectory() as tmp:
    args = subprocess.check_output(['unpack_bootimg', '--boot_img', original.resolve(), '--out', tmp,
                                    '--format', 'mkbootimg', '-0']).rstrip(b'\0').split(b'\0')
    rd = Path(tmp, 'ramdisk')
    rd.write_bytes(ramdisk(lzma.decompress(rd.read_bytes())))
    boot = Path(tmp, 'boot')
    subprocess.run(['mkbootimg', *args, '--output', boot], check=True)
    if boot.stat().st_size > original.stat().st_size:
        raise ValueError('Recovery exceeds the partition')
    with output.open('xb') as f:
        f.write(boot.read_bytes())
        f.truncate(original.stat().st_size)
