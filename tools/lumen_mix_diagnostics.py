#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Relocate diagnostic filenames in two frozen AArch64 release inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

SOURCES = {
    '4f125efa9e023f8b598fc0734215ddfe8d4339cd73491ff36484f58e102a1d29':
        (b'/usr/include/c++/15.1.1/', b'/usr/src/sysroot', 22),
    'b12313087f861f00eeda30fff477391b5e30b2545e0374c42d470fe88782f056':
        (b'/registry/src/', b'/usr/src/cargo', 8),
}


def sections(path):
    result = {}
    table = subprocess.check_output(['readelf', '-SW', path], text=True)
    for line in table.splitlines():
        match = re.match(r'\s*\[\s*\d+\]\s+(\.[^ ]+)\s+\S+\s+[0-9a-f]+\s+([0-9a-f]+)\s+([0-9a-f]+)', line)
        if match:
            result[match[1]] = (int(match[2], 16), int(match[3], 16))
    return result


def contents(data, section):
    start, size = section
    return data[start:start+size]


def relocate(source, target, prefix):
    original = source.read_bytes()
    source_sha = hashlib.sha256(original).hexdigest()
    suffix, public, expected = SOURCES[source_sha]
    if target.exists() or source.resolve() == target.resolve():
        raise ValueError('Choose a new release ELF')
    if not prefix.startswith(b'/') or len(public) > len(prefix) or b'\0' in prefix:
        raise ValueError('Supply the exact absolute compiler prefix in the frozen input')
    original_sections = sections(source)
    subprocess.run(['aarch64-linux-gnu-objcopy', '--strip-debug',
                    '--remove-section=.gnu_debuglink', '--remove-section=.gnu_debugaltlink',
                    source, target], check=True)
    table = sections(target)
    data = bytearray(target.read_bytes())
    start, size = table['.rodata']
    locations = list(re.finditer(re.escape(prefix), data))
    # The two historical project packages contain Rust panic source names
    # and C++ assertion header locations. Disallow changing search paths,
    # relocation entries, code, symbols or other bytes in these artifacts.
    if len(locations) != expected or any(
            not start <= m.start() < m.end() <= start+size
            or not data.startswith(suffix, m.end()) for m in locations):
        raise ValueError('Unexpected diagnostic layout in the stripped release ELF')
    for loc in locations:
        data[loc.start():loc.end()] = public + b'/' * (len(prefix) - len(public))
    note, note_size = table['.note.gnu.build-id']
    name_len, id_len, kind = struct.unpack_from('<III', data, note)
    if (name_len, id_len, kind, note_size) != (4, 20, 3, 36) or data[note+12:note+16] != b'GNU\0':
        raise ValueError('Expected the standard GNU 160-bit ELF build ID')
    old_id = bytes(data[note+16:note+36]).hex()
    data[note+16:note+36] = bytes(id_len)
    new_id = hashlib.sha256(data).digest()[:id_len]
    data[note+16:note+36] = new_id
    preserved = {name: hashlib.sha256(contents(data, table[name])).hexdigest()
                 for name in table if name in ('.text','.dynamic','.dynsym','.dynstr','.plt','.got')
                 or name.startswith(('.rela','.rel.','.gnu.version'))}
    if any(hashlib.sha256(contents(original, original_sections[k])).hexdigest() != v
           for k,v in preserved.items()) or prefix in data:
        raise ValueError('Runtime ABI, code or relocation data differs')
    target.write_bytes(data)
    return dict(input_sha256=source_sha, output_sha256=hashlib.sha256(data).hexdigest(),
                old_build_id=old_id, build_id=new_id.hex(), diagnostic_names=expected,
                preserved_sections=preserved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--prefix', required=True)
    args = parser.parse_args()
    print(json.dumps(relocate(args.source, args.target, args.prefix.encode()), indent=2))


if __name__ == '__main__':
    main()
