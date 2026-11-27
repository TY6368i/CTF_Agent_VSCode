"""Bounded, read-only local attachment access; no host shell execution."""
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import stat
import zipfile
from xml.etree import ElementTree
from .budget import check_stop

MAX_FILE = 8 * 1024 * 1024
MAX_TEXT = 12000
SKIP = {'.git', '.ssh', '.venv', 'node_modules', '__pycache__'}


class FolderWorkspace:
    def __init__(self, root, stop):
        selected = Path(root).expanduser()
        if self._link(selected):
            raise ValueError('링크/정션 파일은 읽지 않습니다.')
        selected = selected.resolve(strict=True)
        if not selected.is_dir() and not selected.is_file():
            raise ValueError('자료 파일 또는 폴더를 선택하세요.')
        self.selection = selected
        self.root = selected.parent if selected.is_file() else selected
        self.stop = stop
        self.files = {}
        self.truncated = False
        if selected.is_file():
            self.files[selected.name] = {'path': selected.name,
                                         'bytes': selected.stat().st_size,
                                         'extension': selected.suffix.lower()}
            return
        visited = 0
        for parent, dirs, files in os.walk(self.root, followlinks=False):
            check_stop(stop)
            visited += 1
            dirs[:] = sorted(d for d in dirs if d not in SKIP and
                             not self._link(Path(parent) / d))
            if visited > 1000:
                self.truncated = True
                break
            for name in sorted(files):
                path = Path(parent) / name
                if self._link(path) or not path.is_file():
                    continue
                rel = path.relative_to(self.root).as_posix()
                if len(self.files) >= 500:
                    self.truncated = True
                    break
                self.files[rel] = {'path': rel, 'bytes': path.stat().st_size,
                                   'extension': path.suffix.lower()}
            if self.truncated:
                break

    @staticmethod
    def _link(path):
        st = path.lstat()
        return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)

    def bytes(self, relative):
        check_stop(self.stop)
        if relative not in self.files or '\\' in relative:
            raise ValueError('목록에 있는 상대 파일 경로만 사용할 수 있습니다.')
        parts = PurePosixPath(relative).parts
        if '..' in parts or PurePosixPath(relative).is_absolute():
            raise ValueError('폴더 밖 경로는 허용하지 않습니다.')
        path = self.root
        for part in parts:
            path = path / part
            if self._link(path):
                raise ValueError('링크/정션 파일은 읽지 않습니다.')
        path.resolve(strict=True).relative_to(self.root)
        if not path.is_file() or path.stat().st_size > MAX_FILE:
            raise ValueError('파일당 읽기·전송 한도는 8 MiB입니다.')
        with path.open('rb') as stream:
            data = stream.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise ValueError('파일 크기 제한 초과')
        check_stop(self.stop)
        return data

    def read(self, relative, offset=0):
        data = self.bytes(relative)
        suffix = Path(relative).suffix.lower()
        kind = 'text'
        if suffix == '.docx':
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                info = archive.getinfo('word/document.xml')
                if info.file_size > MAX_FILE:
                    raise ValueError('DOCX 내부 문서 크기 제한 초과')
                xml = ElementTree.fromstring(archive.read(info))
                text = '\n'.join(''.join(p.itertext()) for p in xml.iter()
                                 if p.tag.endswith('}p'))
        elif suffix == '.pdf':
            from pypdf import PdfReader
            pdf = PdfReader(io.BytesIO(data))
            if len(pdf.pages) > 100:
                raise ValueError('PDF는 100페이지까지 지원합니다.')
            text = '\n'.join(page.extract_text() or '' for page in pdf.pages)
            kind = 'pdf_text_no_ocr'
        elif suffix == '.zip':
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                text = '\n'.join(f'{item.filename}\t{item.file_size}'
                                 for item in archive.infolist()[:500])
            kind = 'archive_listing_no_extraction'
        elif suffix in ('.png', '.jpg', '.jpeg', '.gif', '.webp'):
            from PIL import Image, UnidentifiedImageError
            try:
                with Image.open(io.BytesIO(data)) as image:
                    width, height = image.size
                    if image.format not in ('PNG', 'JPEG', 'GIF', 'WEBP') or width * height > 20_000_000:
                        raise ValueError('지원하지 않거나 너무 큰 사진입니다.')
                    image.verify()
                    text = f'{image.format} 사진 {width}×{height} 픽셀. OCR 텍스트는 없습니다.'
            except (UnidentifiedImageError, OSError, SyntaxError) as exc:
                raise ValueError('사진을 읽을 수 없습니다.') from exc
            kind = 'image_metadata_no_ocr'
        elif suffix in ('.hwp', '.exe', '.dll', '.so', '.elf', '.pcap', '.pcapng'):
            text = data[:4096].hex(' ')
            kind = 'binary_prefix_hex'
        else:
            text = None
            for encoding in ('utf-8-sig', 'utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'cp949'):
                try:
                    text = data.decode(encoding)
                    if '\0' in text:
                        text = None
                    else:
                        break
                except UnicodeError:
                    pass
            if text is None:
                text = data[:4096].hex(' ')
                kind = 'binary_prefix_hex'
        check_stop(self.stop)
        return {'path': relative, 'sha256': hashlib.sha256(data).hexdigest(),
                'bytes': len(data), 'kind': kind, 'offset': offset,
                'text': text[offset:offset + MAX_TEXT], 'total_chars': len(text),
                'truncated': offset + MAX_TEXT < len(text)}
