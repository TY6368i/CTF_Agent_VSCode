import hashlib
import io
import stat
import unittest
import zipfile
from unittest.mock import patch

from dashboard.dreamhack_files import MAX_CANDIDATES, MAX_FILE_BYTES, analyze_attachment


def archive_of(members, compression=zipfile.ZIP_DEFLATED):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=compression) as archive:
        for name, contents in members:
            archive.writestr(name, contents)
    return stream.getvalue()


class DreamhackFileTests(unittest.TestCase):
    def test_literal_offsets_are_bytes_not_character_offsets(self):
        data = '한글\nDH{archive_demo} DH{next}'.encode()
        row, = analyze_attachment('읽기.txt', data)
        self.assertEqual(row['kind'], 'text')
        self.assertEqual(row['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(row['candidates'], [
            {'value': 'DH{archive_demo}', 'offset': data.index(b'DH{archive_demo}')},
            {'value': 'DH{next}', 'offset': data.index(b'DH{next}')},
        ])

    def test_zip_member_evidence_never_comes_from_filenames_or_nested_zip(self):
        link = zipfile.ZipInfo('link')
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        data = archive_of([
            ('DH{in_name}', b'nothing'), ('../escape.txt', b'DH{escape}'),
            (link, b'DH{target}'), ('docs/task.txt', b'notes DH{within}'),
            ('nested.zip', archive_of([('deep.txt', b'DH{inside}')], zipfile.ZIP_STORED)),
        ], zipfile.ZIP_STORED)
        outer, named, task, nested = analyze_attachment('download.zip', data)
        self.assertEqual((outer['kind'], outer['sha256']), ('ZIP', hashlib.sha256(data).hexdigest()))
        self.assertEqual(outer['candidates'], [])
        self.assertIn('2개', outer['note'])
        self.assertFalse(named['candidates'] or nested['candidates'])
        self.assertEqual((task['name'], task['candidates']), ('docs/task.txt', [{'value':'DH{within}', 'offset':6}]))
        self.assertIn('중첩', nested['note'])

    def test_limits_and_malformed_archive_are_reported(self):
        with self.assertRaises(ValueError):
            analyze_attachment('oversized.bin', b'0' * (MAX_FILE_BYTES + 1))
        with self.assertRaises(ValueError):
            analyze_attachment('../bad', b'')
        malformed, = analyze_attachment('broken.zip', b'PK\x03\x04DH{in_header}')
        self.assertEqual(malformed['candidates'], [])
        self.assertTrue(malformed['note'])
        data = archive_of([('large', b'x' * (2 * 1024**2 + 1)), ('small', b'DH{sample}' * 30)])
        outer, small = analyze_attachment('bounded', data)
        self.assertIn('크기 한도', outer['note'])
        self.assertEqual(len(small['candidates']), MAX_CANDIDATES)
        self.assertTrue(small['note'])

    def test_encrypted_entries_and_corrupt_members_are_skipped(self):
        data = bytearray(archive_of([('damaged', b'unique_content'), ('encrypted', b'protected')], zipfile.ZIP_STORED))
        data[data.index(b'unique_content')] ^= 1
        central = data.rfind(b'PK\x01\x02')
        data[central + 8] |= 1
        outer, = analyze_attachment('mixed.zip', bytes(data))
        self.assertIn('읽기 오류 1개', outer['note'])
        self.assertIn('암호화', outer['note'])

    def test_member_count_and_expanded_limit(self):
        data = archive_of([(str(i), b'12345') for i in range(70)])
        with patch('dashboard.dreamhack_files.MAX_EXPANDED_BYTES', 12):
            outer, first, second = analyze_attachment('count.zip', data)
        self.assertEqual((first['name'], second['name']), ('0', '1'))
        self.assertIn('크기 한도 62개', outer['note'])
        self.assertIn('64개 항목 한도 6개', outer['note'])

    def test_format_comes_from_file_bytes(self):
        pe = b'MZ' + bytes(58) + (64).to_bytes(4, 'little') + b'PE\x00\x00'
        for name, data, kind in [('a.txt', b'\x7fELF\0', 'ELF'), ('b', pe, 'PE'),
                                 ('c.exe', b'MZ\x01', 'binary')]:
            with self.subTest(name=name):
                self.assertEqual(analyze_attachment(name, data)[0]['kind'], kind)
