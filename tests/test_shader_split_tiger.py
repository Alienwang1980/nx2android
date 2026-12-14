"""Tiger shader libraries, including variable v2 metadata and split archives."""

import importlib.util
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

TOOLS = Path(__file__).resolve().parents[1] / 'nxnative/dm/gfx/tools'
sys.path.insert(0, str(TOOLS))
from tiger import cdrm, library_sections


def section(stage):
    code = bytearray(0x100)
    code[:4] = bytes.fromhex('78563412')   # GFX magics: both stages in these tests are graphics
    struct.pack_into('<I', code, 0x30, (1 if stage == 'vs' else 5) << 10)
    ctl = bytearray(0x880)
    ctl[:4] = bytes.fromhex('34127698')
    struct.pack_into('<I', ctl, 0x20, len(ctl))
    struct.pack_into('<I', ctl, 0x704, len(code))
    return bytes(ctl), bytes(code)


VS, PS = section('vs'), section('ps')


def record(shader, metadata=b''):
    ctl, code = shader
    return (struct.pack('<6I', 0xbaadf00d, 24 + len(metadata) + len(code) + len(ctl),
                        0, 0, len(code) << 16, len(ctl) | 0x2000000) + metadata + code + ctl)


def library(version, shader, metadata=b''):
    table = struct.pack('<I', 8 + (4 if version == 1 else 16))
    if version == 2:
        table += struct.pack('<3I', 0xffffffff, 0xffffffff, 0xffffffff)
    body = record(shader, metadata)
    return struct.pack('<3I', version, len(table), 8 + len(table) + len(body)) + table + body


def compressed(raw):
    first, second = raw[:100], raw[100:]
    second_packed = zlib.compress(second)
    table = struct.pack('<4s7I', b'CDRM', 0, 2, 0, len(first) << 8 | 1, len(first),
                        len(second) << 8 | 2, len(second_packed))
    return table + first + bytes(-len(first) % 16) + second_packed


class TigerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('DM_GAME', '0100000000010000')
        spec = importlib.util.spec_from_file_location('split_tiger_under_test', TOOLS / 'shader_split.py')
        cls.split = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.split)

    def test_scanner_follows_collection_in_one_part_to_libraries_in_another(self):
        pixel = compressed(library(1, PS))
        vertex = compressed(library(2, VS, bytes(range(18))))
        refs = struct.pack('<4I', 0x09000001, 0x801, len(pixel), 0)
        refs += struct.pack('<4I', 0x09000002, 0x1001, len(vertex), 0)
        # Duplicate references are common, and unrelated resource ranges are not read.
        refs += refs[:16] + struct.pack('<4I', 0x05000003, 0x1001, 0, 0)
        collection = struct.pack('<8I', 22, 3, 0, 0, 0, 0, 4, 0) + bytes(80) + b'a\0\0' + refs
        header = struct.pack('<4s4I32s4I', b'TAFS', 3, 2, 1, 0, b'nx-dev', 5, 0, len(collection), 0x800)
        with tempfile.TemporaryDirectory() as tmp:
            first, second = (Path(tmp) / f'pack.{n:03}.tiger' for n in range(2))
            first.write_bytes(header.ljust(0x800, b'\0') + collection)
            second.write_bytes((bytes(0x800) + pixel).ljust(0x1000, b'\0') + vertex)
            _, keys, pairs, extra = self.split.scan_file((str(first), first.name))
            continuation = self.split.scan_file((str(second), second.name))
        self.assertEqual(extra, {})
        self.assertEqual(pairs, set())
        self.assertEqual({k: v[1:] for k, v in keys.items()},
                         {self.split.skey(*VS): ('vs', *VS),
                          self.split.skey(*PS): ('ps', *PS)})
        self.assertTrue(all(v[0].startswith('/pack.001.tiger#TIGER@') for v in keys.values()))
        self.assertEqual(continuation, (second.name, {}, set(), {}))

    def test_invalid_record_offsets_and_inflated_size_are_rejected(self):
        raw = bytearray(library(1, PS))
        struct.pack_into('<I', raw, 12, 4)
        with self.assertRaisesRegex(SystemExit, 'record outside its data range'):
            list(library_sections(raw, '/bad'))

        stream = bytearray(compressed(library(1, PS)))
        struct.pack_into('<I', stream, 24, 1 << 8 | 2)
        with self.assertRaisesRegex(SystemExit, 'overlong CDRM zlib block'):
            cdrm(stream, '/bad')


if __name__ == '__main__':
    unittest.main()
