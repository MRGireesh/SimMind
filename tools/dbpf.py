"""Writes and reads The Sims 4 package files (DBPF 2.1), for the build. Plain Python, no other tools.

Only what the build needs: uncompressed resources, written in the layout the game reads. read() is used by the
build to check every file it writes. If the game ever refuses a package written here, build with s4tk instead:
python3.7 tools/build.py <folder with node_modules/@s4tk>.
"""
import struct

HEADER_SIZE = 96
INDEX_FLAGS = 0         # no field is shared by every entry


def write(path, resources):
    """resources: list of (type, group, instance, bytes)."""
    body = bytearray()
    entries = []
    for kind, group, instance, data in resources:
        entries.append((kind, group, instance, HEADER_SIZE + len(body), len(data)))
        body += data
    index = bytearray(struct.pack('<I', INDEX_FLAGS))
    for kind, group, instance, offset, size in entries:
        index += struct.pack('<IIIIIIIHH', kind, group, instance >> 32, instance & 0xFFFFFFFF, offset,
                             size | 0x80000000, size, 0x0000, 1)
    index_position = HEADER_SIZE + len(body)
    header = bytearray(HEADER_SIZE)
    header[0:4] = b'DBPF'
    struct.pack_into('<II', header, 4, 2, 1)                    # version 2.1
    struct.pack_into('<I', header, 36, len(entries))            # how many resources
    struct.pack_into('<I', header, 44, len(index))              # index size in bytes
    struct.pack_into('<I', header, 60, 3)                       # index minor version
    struct.pack_into('<I', header, 64, index_position)          # where the index starts
    with open(path, 'wb') as f:
        f.write(bytes(header) + bytes(body) + bytes(index))


def read(path):
    """[(type, group, instance, bytes)] from an uncompressed package."""
    with open(path, 'rb') as f:
        blob = f.read()
    assert blob[:4] == b'DBPF' and struct.unpack_from('<II', blob, 4) == (2, 1), 'not a DBPF 2.1 package'
    count, = struct.unpack_from('<I', blob, 36)
    size, = struct.unpack_from('<I', blob, 44)
    position, = struct.unpack_from('<I', blob, 64)
    flags, = struct.unpack_from('<I', blob, position)
    assert flags == 0, 'packages with shared index fields are not read here'
    assert size == 4 + count * 32
    found = []
    for n in range(count):
        kind, group, high, low, offset, packed, memory, compression, _ = struct.unpack_from(
            '<IIIIIIIHH', blob, position + 4 + n * 32)
        assert compression == 0, 'compressed resources are not read here'
        length = packed & 0x7FFFFFFF
        assert length == memory
        found.append((kind, group, high << 32 | low, blob[offset:offset + length]))
    return found
