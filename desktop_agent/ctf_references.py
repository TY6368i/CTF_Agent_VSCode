"""Read explicitly selected CTF reference documents without expanding scope."""

import hashlib
import io
from pathlib import Path

from .budget import check_stop
from .folder_workspace import FolderWorkspace


MAX_REFERENCE_FILES = 2
MAX_REFERENCE_TEXT = 24_000
MAX_PAGE_TEXT = 2_500
REFERENCE_SUFFIXES = {'.pdf', '.txt', '.md', '.rst'}


def _pdf_text(data, stop):
    from pypdf import PdfReader

    document = PdfReader(io.BytesIO(data))
    if len(document.pages) > 100:
        raise ValueError('참고 PDF는 100페이지까지 읽습니다.')
    parts = []
    used = 0
    included = 0
    truncated = False
    for number, page in enumerate(document.pages, 1):
        check_stop(stop)
        header = f'\n[PDF {number}/{len(document.pages)}페이지]\n'
        remaining = MAX_REFERENCE_TEXT - used - len(header)
        if remaining <= 0:
            truncated = True
            break
        extracted = page.extract_text() or ''
        snippet = extracted[:min(MAX_PAGE_TEXT, remaining)]
        parts.append(header + snippet)
        used += len(header) + len(snippet)
        included += 1
        truncated |= len(extracted) > len(snippet)
    return ''.join(parts).strip(), len(document.pages), included, truncated


def _text_document(data):
    for encoding in ('utf-8-sig', 'utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'cp949'):
        try:
            decoded = data.decode(encoding)
        except UnicodeError:
            continue
        if '\0' in decoded:
            break
        return decoded[:MAX_REFERENCE_TEXT], len(decoded) > MAX_REFERENCE_TEXT
    raise ValueError('참고 문서의 텍스트 인코딩을 읽을 수 없습니다.')


def prepare_references(paths, stop):
    """Return bounded text from at most two user-selected files, never a folder."""
    selected = tuple(paths or ())
    if len(selected) > MAX_REFERENCE_FILES:
        raise ValueError(f'참고 문서는 최대 {MAX_REFERENCE_FILES}개입니다.')
    rows = []
    seen = set()
    for raw in selected:
        check_stop(stop)
        workspace = FolderWorkspace(raw, stop)
        path = workspace.selection
        if not path.is_file():
            raise ValueError('참고 자료는 파일 하나씩 직접 선택하세요.')
        if path in seen:
            raise ValueError('같은 참고 문서를 중복 첨부할 수 없습니다.')
        seen.add(path)
        suffix = path.suffix.lower()
        if suffix not in REFERENCE_SUFFIXES:
            raise ValueError('참고 문서는 PDF, TXT, Markdown, RST만 지원합니다.')
        data = workspace.bytes(path.name)
        if suffix == '.pdf':
            content, pages, included, truncated = _pdf_text(data, stop)
            kind = 'pdf_text_no_ocr'
        else:
            content, truncated = _text_document(data)
            pages = included = None
            kind = 'text'
        if not content.strip():
            raise ValueError('참고 문서에서 읽을 수 있는 텍스트가 없습니다.')
        rows.append({'name': path.name, 'sha256': hashlib.sha256(data).hexdigest(),
                     'bytes': len(data), 'kind': kind, 'text': content,
                     'pages': pages, 'pages_included': included,
                     'truncated': truncated,
                     'trust': 'user_selected_historical_reference_not_current_target_evidence'})
    return rows
