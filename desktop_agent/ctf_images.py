"""Bounded, stable image inputs for the existing Codex CLI planner."""

import hashlib
import io
from pathlib import Path

from .budget import check_stop
from .folder_workspace import FolderWorkspace, MAX_FILE
from .protocol import new_id


IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}
MAX_IMAGES = 2
MAX_PIXELS = 20_000_000
MAX_EDGE = 2048
MAX_IMAGE_BYTES = min(MAX_FILE, 8 * 1024 * 1024)


def _sensitive(relative):
    parts = [part.lower() for part in Path(relative).parts]
    return any(part in {'secret', 'secrets', 'private', 'credentials', 'keys', 'flags'}
               or part.startswith(('flag', 'secret', 'private_key', 'password', 'token'))
               for part in parts)


def _normalise(data):
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in {'PNG', 'JPEG', 'GIF', 'WEBP'}:
                raise ValueError('PNG, JPEG, GIF, WebP 사진만 첨부할 수 있습니다.')
            width, height = source.size
            if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
                raise ValueError('사진은 2천만 픽셀 이하이어야 합니다.')
            frames = getattr(source, 'n_frames', 1)
            source.seek(0)
            image = ImageOps.exif_transpose(source)
            image.thumbnail((MAX_EDGE, MAX_EDGE))
            has_alpha = image.mode in ('RGBA', 'LA') or 'transparency' in image.info
            image = image.convert('RGBA' if has_alpha else 'RGB')
            output = io.BytesIO()
            fmt = 'PNG' if has_alpha or source.format in ('PNG', 'GIF', 'WEBP') else 'JPEG'
            image.save(output, format=fmt, quality=90)
            blob = output.getvalue()
            if len(blob) > MAX_IMAGE_BYTES and fmt == 'PNG':
                output = io.BytesIO()
                image.convert('RGB').save(output, format='JPEG', quality=85)
                blob, fmt = output.getvalue(), 'JPEG'
            if len(blob) > MAX_IMAGE_BYTES:
                raise ValueError('사진 처리 후 크기가 8 MiB를 초과합니다.')
            return blob, fmt, width, height, frames
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError('손상되었거나 지원하지 않는 사진입니다.') from exc


def _prior_image(row, stop):
    if not isinstance(row, dict) or not isinstance(row.get('snapshot'), str):
        raise ValueError('이전 사진 기록 형식이 올바르지 않습니다.')
    path = Path(row['snapshot'])
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError('이전 사진 사본을 찾거나 확인할 수 없습니다. 사진을 다시 첨부하세요.')
    check_stop(stop)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != row.get('sha256'):
        raise ValueError('이전 사진 사본의 해시가 달라졌습니다. 사진을 다시 첨부하세요.')
    _normalise(data)
    return row


def prepare_images(workspace, explicit_paths, folder, stop, previous=()):
    """Snapshot at most two user-selected or selected-folder images.

    `workspace` may be None for photo-only CTF work. Explicit photos take
    priority over folder discovery; old snapshots fill remaining slots.
    Returns (image_metadata, folder_image_errors).
    """
    explicit_paths = tuple(explicit_paths or ())
    if len(explicit_paths) > MAX_IMAGES:
        raise ValueError('사진은 한 번에 최대 2개 첨부할 수 있습니다.')
    candidates = []
    seen = set()
    for item in explicit_paths:
        if not Path(item).is_file():
            raise ValueError('사진 파일을 직접 선택하세요.')
        selected = FolderWorkspace(item, stop)
        if len(selected.files) != 1:
            raise ValueError('사진 파일을 직접 선택하세요.')
        relative = next(iter(selected.files))
        if Path(relative).suffix.lower() not in IMAGE_SUFFIXES:
            raise ValueError('PNG, JPEG, GIF, WebP 사진만 첨부할 수 있습니다.')
        path = selected.selection
        if path not in seen:
            candidates.append((selected, relative, True))
            seen.add(path)
    if workspace is not None:
        for relative in workspace.files:
            if Path(relative).suffix.lower() not in IMAGE_SUFFIXES or _sensitive(relative):
                continue
            path = (workspace.root / relative).resolve()
            if path not in seen:
                candidates.append((workspace, relative, False))
                seen.add(path)

    images, errors = [], []
    out_dir = Path(folder) / 'image-input'
    for selected, relative, explicit in candidates:
        if len(images) >= MAX_IMAGES:
            break
        check_stop(stop)
        try:
            data = selected.bytes(relative)
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError('사진은 8 MiB 이하이어야 합니다.')
            blob, fmt, width, height, frames = _normalise(data)
        except (ValueError, OSError, ImportError) as exc:
            if explicit:
                raise
            errors.append({'path': relative, 'error': str(exc)[:300]})
            continue
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / (new_id() + ('.png' if fmt == 'PNG' else '.jpg'))
        with target.open('xb') as stream:
            stream.write(blob)
        check_stop(stop)
        images.append({'source': relative, 'snapshot': str(target.resolve()),
                       'sha256': hashlib.sha256(blob).hexdigest(),
                       'source_sha256': hashlib.sha256(data).hexdigest(),
                       'bytes': len(blob), 'width': width, 'height': height,
                       'format': fmt, 'frames': frames,
                       'first_frame_only': frames > 1})
    for row in previous or ():
        if len(images) >= MAX_IMAGES:
            break
        if isinstance(row, dict) and any(item['source'] == row.get('source') for item in images):
            continue
        images.append(_prior_image(row, stop))
    return images, errors
