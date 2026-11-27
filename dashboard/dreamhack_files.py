"""Read bounded local attachment bytes and locate literal Dreamhack flag candidates."""
import hashlib
import io
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from collections import Counter
from pathlib import PureWindowsPath


MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_MEMBER_BYTES = 2 * 1024 * 1024
MAX_EXPANDED_BYTES = 8 * 1024 * 1024
MAX_MEMBERS = 64
MAX_CANDIDATES = 16
MAX_DIRECTORY_BYTES = 128 * 1024
_END_RECORD = struct.Struct('<4s4H2IH')
_CANDIDATE = re.compile(rb'DH\{[\x20-\x7a\x7c\x7e]{1,160}\}')
_CONTROL_BYTE = re.compile(rb'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_ZIP_PREFIXES = (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')


def _safe_name(name, *, member=False):
    if not isinstance(name, str) or not name or len(name) > 255:
        return False
    if '\\' in name or ':' in name or (not member and '/' in name):
        return False
    if any(unicodedata.category(ch) in ('Cc', 'Cf', 'Cs') for ch in name):
        return False
    return all(part not in ('', '.', '..') and not part.endswith((' ', '.'))
               and not PureWindowsPath(part).is_reserved() for part in name.split('/'))


def _kind(data):
    if data.startswith(_ZIP_PREFIXES):
        return 'ZIP'
    if data.startswith(b'\x7fELF'):
        return 'ELF'
    if data.startswith(b'MZ') and len(data) >= 64:
        offset = int.from_bytes(data[60:64], 'little')
        if offset >= 64 and data[offset:offset + 4] == b'PE\x00\x00':
            return 'PE'
    if not _CONTROL_BYTE.search(data):
        try:
            data.decode('utf-8-sig')
            return 'text'
        except UnicodeDecodeError:
            pass
    return 'binary'


def _record(name, data, remaining):
    kind = _kind(data)
    row = {'name': name, 'kind': kind, 'size': len(data),
           'sha256': hashlib.sha256(data).hexdigest(), 'candidates': [], 'note': ''}
    if kind != 'ZIP':
        for match in _CANDIDATE.finditer(data):
            if len(row['candidates']) >= remaining:
                row['note'] = f'전체 후보는 처음 {MAX_CANDIDATES}개까지 표시합니다.'
                break
            row['candidates'].append({'value': match.group().decode('ascii'), 'offset': match.start()})
    return row


def _check_directory(data):
    # ZipFile materializes the central directory. Bound that allocation before opening it.
    offset = data.rfind(b'PK\x05\x06', max(0, len(data) - 65535 - _END_RECORD.size))
    if offset < 0 or offset + _END_RECORD.size > len(data):
        raise ValueError('ZIP 끝 레코드를 읽을 수 없습니다.')
    _, disk, first_disk, _, count, size, position, comment = _END_RECORD.unpack_from(data, offset)
    if offset + _END_RECORD.size + comment != len(data):
        raise ValueError('ZIP 끝 레코드의 길이가 맞지 않습니다.')
    if (disk or first_disk or count == 65535 or position == 0xffffffff
            or data[max(0, offset - 20):offset - 16] == b'PK\x06\x07'):
        raise ValueError('분할 ZIP과 ZIP64는 내부 분석 범위 밖입니다.')
    if size > MAX_DIRECTORY_BYTES:
        raise ValueError('ZIP 파일 목록이 128 KiB를 초과합니다.')


def analyze_attachment(filename: str, data: bytes) -> list[dict]:
    """Return a container row followed by readable member rows. Offsets are zero-based bytes."""
    if not _safe_name(filename):
        raise ValueError('첨부 파일 이름을 확인해 주세요.')
    if not isinstance(data, bytes) or len(data) > MAX_FILE_BYTES:
        raise ValueError('첨부 파일은 8 MiB 이하만 읽을 수 있습니다.')
    outer = _record(filename, data, MAX_CANDIDATES)
    rows = [outer]
    if outer['kind'] != 'ZIP':
        if filename.lower().endswith('.zip'):
            outer['note'] = 'ZIP 형식 서명이 없어 내부 파일을 읽지 않았습니다.'
        return rows

    skips = Counter()
    expanded = 0
    remaining = MAX_CANDIDATES
    try:
        _check_directory(data)
    except ValueError as exc:
        outer['note'] = str(exc)
        return rows
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_MEMBERS:
                skips['64개 항목 한도'] = len(entries) - MAX_MEMBERS
            for info in entries[:MAX_MEMBERS]:
                if info.is_dir():
                    continue
                mode = stat.S_IFMT(info.external_attr >> 16)
                if (not _safe_name(info.orig_filename, member=True)
                        or not _safe_name(info.filename, member=True)
                        or mode not in (0, stat.S_IFREG) or info.external_attr & 0x410):
                    skips['경로 또는 특수 파일'] += 1
                    continue
                if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    skips['암호화 또는 미지원 압축'] += 1
                    continue
                if not 0 <= info.header_offset < len(data) or info.compress_size > len(data):
                    skips['읽기 오류'] += 1
                    continue
                if info.file_size > MAX_MEMBER_BYTES or expanded + info.file_size > MAX_EXPANDED_BYTES:
                    skips['크기 한도'] += 1
                    continue
                expanded += info.file_size
                try:
                    with archive.open(info) as member:
                        contents = member.read(info.file_size + 1)
                    if len(contents) != info.file_size:
                        raise zipfile.BadZipFile('invalid member size')
                except (zipfile.BadZipFile, ValueError, EOFError, OSError, NotImplementedError, zlib.error):
                    skips['읽기 오류'] += 1
                    continue
                row = _record(info.filename, contents, remaining)
                if row['kind'] == 'ZIP':
                    row['note'] = '중첩 ZIP은 해시와 크기만 기록합니다.'
                remaining -= len(row['candidates'])
                rows.append(row)
    except (zipfile.BadZipFile, ValueError, EOFError, OSError, NotImplementedError):
        outer['note'] = 'ZIP 파일 목록을 읽을 수 없습니다.'
        return rows
    outer['note'] = f'내부 파일 {len(rows) - 1}개 확인.'
    if skips:
        outer['note'] += ' 제외: ' + ', '.join(f'{reason} {count}개' for reason, count in skips.items())
    return rows
