"""Bounded challenge previews and selected file transfers to Kali."""

import hashlib
from pathlib import Path
import re

from .attachment_upload import upload_bytes
from .budget import check_stop
from .folder_workspace import FolderWorkspace, MAX_FILE
from .protocol import exact, new_id


MAX_MANIFEST = 40
MAX_PREVIEWS = 12
MAX_UPLOADS = 6
MAX_TOTAL_UPLOAD = 24 * 1024 * 1024
BINARY_SUFFIXES = {'.bin', '.elf', '.so', '.dll', '.exe', '.zip'}
SOURCE_SUFFIXES = {'.c', '.h', '.cc', '.cpp', '.py', '.js', '.json', '.sh', '.txt'}
SOURCE_NAMES = {'dockerfile', 'makefile', 'readme', 'requirements.txt'}


def verify_prior_attachments(attachments, selected_root, transport_factory, folder,
                             stop, on_pending, on_complete):
    """Verify reused Kali paths; return False for a definite missing/stale file.

    An SSH error or invalid response never calls on_complete. The caller's
    pending verification remains in the journal for manual review.
    """
    if not isinstance(attachments, dict):
        return False
    previews = attachments.get('previews')
    if not isinstance(previews, list):
        return False
    uploaded = [row for row in previews if isinstance(row, dict) and row.get('remote_path')]
    if not uploaded or len(uploaded) != attachments.get('uploaded_count'):
        return False
    workspace = FolderWorkspace(selected_root, stop) if selected_root else None
    for row in uploaded:
        relative = row.get('path')
        digest = row.get('sha256')
        size = row.get('bytes')
        if (not isinstance(relative, str) or not isinstance(digest, str)
                or not re.fullmatch('[a-f0-9]{64}', digest)
                or type(size) is not int or not 0 <= size <= MAX_FILE):
            return False
        if workspace:
            if relative not in workspace.files:
                return False
            try:
                current = workspace.bytes(relative)
            except (OSError, ValueError):
                return False
            if len(current) != size or hashlib.sha256(current).hexdigest() != digest:
                return False
    transport = transport_factory()
    for row in uploaded:
        check_stop(stop)
        ident = new_id()
        payload = {'verify_upload': True, 'id': ident, 'path': row['remote_path'],
                   'sha256': row['sha256'], 'bytes': row['bytes']}
        on_pending(ident, row, payload)
        result = transport.invoke(payload, Path(folder) / 'attachment-verify' / ident,
                                  stop, 30)
        exact(result, ('id', 'path', 'state', 'sha256', 'bytes'), 'Kali 첨부 확인')
        if (result['id'] != ident or result['path'] != row['remote_path']
                or result['state'] not in ('match', 'missing', 'mismatch')
                or not isinstance(result['sha256'], str)
                or type(result['bytes']) is not int or result['bytes'] < 0
                or (result['state'] == 'match' and
                    (result['sha256'] != row['sha256'] or result['bytes'] != row['bytes']))):
            raise ValueError('다른 파일의 Kali 첨부 확인 결과입니다.')
        on_complete(ident, row, result)
        if result['state'] != 'match':
            return False
    return True


def _sensitive(path):
    name = Path(path).name.lower()
    parents = {part.lower() for part in Path(path).parts[:-1]}
    return (name in {'.env', 'id_rsa', 'id_ed25519', 'password', 'passwd', 'token', 'key'}
            or bool(parents & {'secret', 'secrets', 'private', 'credentials', 'keys', 'flags'})
            or Path(name).suffix in {'.pem', '.key', '.p12', '.pfx', '.kdbx'}
            or name.startswith(('flag', 'secret', 'private_key', 'password', 'token')))


def _upload_candidate(path, data):
    name = Path(path).name.lower()
    return (Path(path).suffix.lower() in BINARY_SUFFIXES | SOURCE_SUFFIXES
            or name in SOURCE_NAMES
            or data.startswith((b'\x7fELF', b'MZ')))


def prepare_attachments(root, transport_factory, folder, stop, on_pending, on_complete):
    """Read selected files, then upload a few challenge files with journal hooks.

    Callbacks receive (action_id, relative_path) and
    (action_id, relative_path, verified_upload_result). A failed/uncertain
    transfer intentionally never calls on_complete, leaving caller pending.
    """
    workspace = FolderWorkspace(root, stop)
    entries = list(workspace.files.values())
    visible = entries[:MAX_MANIFEST]
    manifest = [{**entry, 'excluded_from_preview': _sensitive(entry['path'])}
                for entry in visible]
    previews = []
    transport = None
    uploaded_bytes = 0
    uploaded_count = 0

    for entry in visible:
        check_stop(stop)
        relative = entry['path']
        if _sensitive(relative):
            continue
        if entry['bytes'] > MAX_FILE:
            continue

        if len(previews) < MAX_PREVIEWS:
            try:
                preview = workspace.read(relative)
            except (ValueError, OSError, ImportError) as exc:
                previews.append({'path': relative, 'preview_error': str(exc)[:300]})
            else:
                previews.append({key: preview[key] for key in ('path', 'sha256', 'bytes', 'kind')})
                previews[-1]['text'] = preview['text'][:2500]

        if uploaded_count >= MAX_UPLOADS or uploaded_bytes + entry['bytes'] > MAX_TOTAL_UPLOAD:
            continue
        data = workspace.bytes(relative)
        if not _upload_candidate(relative, data):
            continue

        if transport is None:
            transport = transport_factory()
        ident = new_id()
        check_stop(stop)
        on_pending(ident, relative)
        result = upload_bytes(transport, data, Path(relative).name,
                              Path(folder) / 'attachment-upload' / ident, stop)
        check_stop(stop)
        on_complete(ident, relative, result)
        uploaded_count += 1
        uploaded_bytes += len(data)
        for row in previews:
            if row['path'] == relative:
                row['remote_path'] = result['path']
                break
        else:
            previews.append({'path': relative, 'sha256': result['sha256'],
                             'bytes': result['bytes'], 'kind': 'binary_uploaded',
                             'text': '', 'remote_path': result['path']})

    return {'root': str(workspace.root), 'selection': str(workspace.selection),
            'manifest': manifest,
            'manifest_truncated': workspace.truncated or len(entries) > len(visible),
            'previews': previews, 'uploaded_count': uploaded_count}
