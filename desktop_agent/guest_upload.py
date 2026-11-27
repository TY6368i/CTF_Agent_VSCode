"""Bundled into guest_runner; Linux only. No model-supplied destination path."""
import base64
import hashlib
import os
from pathlib import Path
import re
import tempfile


def receive_upload(r):
    if set(r) != {'upload', 'id', 'name', 'offset', 'size', 'sha256', 'data'}:
        raise ValueError('Upload fields')
    if not re.fullmatch(r'[a-f0-9-]{36}', r['id']):
        raise ValueError('Upload ID')
    name = r['name']
    if not isinstance(name, str) or name in ('', '.', '..') or '/' in name or '\\' in name or '\0' in name:
        raise ValueError('Upload name')
    if (type(r['offset']) is not int or type(r['size']) is not int
            or not 0 <= r['offset'] <= r['size'] <= 8 * 1024 * 1024
            or not re.fullmatch('[a-f0-9]{64}', r['sha256'])):
        raise ValueError('Upload bounds')
    data = base64.b64decode(r['data'], validate=True)
    if len(data) > 48000 or r['offset'] + len(data) > r['size']:
        raise ValueError('Chunk bounds')
    directory = Path(tempfile.gettempdir()) / ('ctf-attachment-' + r['id'])
    if r['offset'] == 0:
        directory.mkdir(mode=0o700)  # exclusive; never reuse interrupted transfers
    if directory.is_symlink() or directory.stat().st_uid != os.getuid():
        raise ValueError('Upload directory owner')
    path = directory / name
    flags = os.O_WRONLY | os.O_NOFOLLOW
    flags |= os.O_CREAT | os.O_EXCL if r['offset'] == 0 else os.O_APPEND
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, 'ab') as f:
        if os.fstat(f.fileno()).st_size != r['offset']:
            raise ValueError('Unexpected chunk offset')
        f.write(data)
    complete = path.stat().st_size == r['size']
    if complete and hashlib.sha256(path.read_bytes()).hexdigest() != r['sha256']:
        raise ValueError('Upload hash mismatch')
    return {'id': r['id'], 'path': str(path), 'offset': r['offset'] + len(data),
            'sha256': r['sha256'], 'complete': complete}


def verify_upload(r):
    """Read only a prior private upload and report its current digest."""
    if set(r) != {'verify_upload', 'id', 'path', 'sha256', 'bytes'} or r['verify_upload'] is not True:
        raise ValueError('Verify upload fields')
    if not isinstance(r['id'], str) or not re.fullmatch(r'[a-f0-9-]{36}', r['id']):
        raise ValueError('Verify upload ID')
    if (not isinstance(r['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', r['sha256'])
            or type(r['bytes']) is not int or not 0 <= r['bytes'] <= 8 * 1024 * 1024):
        raise ValueError('Verify upload digest')
    if not isinstance(r['path'], str):
        raise ValueError('Verify upload path')
    path = Path(r['path'])
    temp = Path(tempfile.gettempdir())
    if (not path.is_absolute() or path.parent.parent != temp
            or not re.fullmatch(r'ctf-attachment-[a-f0-9-]{36}', path.parent.name)
            or path.name in ('', '.', '..') or '\0' in r['path']):
        raise ValueError('Verify upload path')
    if not path.exists():
        return {'id': r['id'], 'path': r['path'], 'state': 'missing', 'sha256': '', 'bytes': 0}
    if (path.parent.is_symlink() or path.parent.stat().st_uid != os.getuid()
            or path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid()):
        raise ValueError('Verify upload owner or type')
    if path.stat().st_size > 8 * 1024 * 1024:
        return {'id': r['id'], 'path': r['path'], 'state': 'mismatch',
                'sha256': '', 'bytes': path.stat().st_size}
    data = path.read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    status = 'match' if actual == r['sha256'] and len(data) == r['bytes'] else 'mismatch'
    return {'id': r['id'], 'path': r['path'], 'state': status,
            'sha256': actual, 'bytes': len(data)}
