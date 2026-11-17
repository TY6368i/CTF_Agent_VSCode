"""Inspect real DOM controls; no screenshots, hidden endpoints or guessed clicks."""
import re
from urllib.parse import urlparse


class ComposerSelectionError(RuntimeError):
    pass


EDITABLE_SELECTOR = 'textarea, [contenteditable="true"], [contenteditable=""], [contenteditable="plaintext-only"], [role="textbox"]'

# Read attributes only. Never include drafts, chat messages or complete HTML.
EDITOR_METADATA = """e => ({
    tag: e.tagName.toLowerCase(),
    id: (e.id || '').slice(0, 160),
    role: e.getAttribute('role') || '',
    label: (e.getAttribute('aria-label') || '').slice(0, 160),
    placeholder: (e.getAttribute('placeholder') || e.getAttribute('data-placeholder') || '').slice(0, 160),
    testid: (e.getAttribute('data-testid') || '').slice(0, 160),
    connected: e.isConnected,
    editor_root: e.tagName === 'TEXTAREA' ||
        (e.isContentEditable && !(e.parentElement && e.parentElement.isContentEditable)),
    restricted: !!e.closest('aside, nav, [role="dialog"], [aria-modal="true"], [data-message-author-role]')
})"""

FOCUSED_EDITOR = """() => {
    if (!document.hasFocus()) return null;
    let e = document.activeElement;
    while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;
    if (!e) return null;
    if (e.tagName === 'TEXTAREA') return e;
    if (!e.isContentEditable) return null;
    while (e.parentElement && e.parentElement.isContentEditable) e = e.parentElement;
    return e;
}"""


def is_chat_url(url):
    parsed = urlparse(url)
    return parsed.scheme == 'https' and parsed.hostname == 'chatgpt.com'


def chat_pages(context):
    return [page for page in context.pages if not page.is_closed() and is_chat_url(page.url)]


def choose_page(context, current, pinned=None):
    pages = chat_pages(context)
    if pinned in pages:
        return pinned
    visible = []
    for page in pages:
        try:
            if page.evaluate('() => document.visibilityState === "visible"'):
                visible.append(page)
        except Exception:
            continue  # A navigation may be replacing this document.
    if len(visible) == 1:
        return visible[0]
    if current in pages:
        return current
    if len(pages) == 1:
        return pages[0]
    if len(pages) > 1:
        raise ComposerSelectionError('GPT 탭이 여러 개입니다. 전용 브라우저에서 사용할 GPT 탭 하나만 남겨 주세요.')
    return current if current is not None and not current.is_closed() else None


def chat_frames(page):
    # External login/challenge frames are deliberately excluded.
    return [frame for frame in page.frames if is_chat_url(frame.url)]


def inspect_editor(editor, generic=False):
    try:
        meta = editor.evaluate(EDITOR_METADATA)
        meta['visible'] = editor.is_visible()
        meta['editable'] = editor.is_editable(timeout=400)
        usable = meta['connected'] and meta['editor_root'] and meta['visible'] and meta['editable']
        if generic:
            labels = ' '.join(meta.get(key, '') for key in ('role', 'label', 'placeholder'))
            usable = usable and not meta['restricted'] and not re.search(r'search|검색|찾기', labels, re.I)
        meta['usable'] = bool(usable)
        return meta
    except Exception as exc:
        return {'usable': False, 'error_type': type(exc).__name__}


def collect_editors(page, selectors, generic=False):
    candidates, records = [], []
    # A CSS union deduplicates controls matched by more than one selector.
    selector = EDITABLE_SELECTOR if generic else ', '.join(selectors)
    if not selector:
        return candidates, records
    for frame_index, frame in enumerate(chat_frames(page)):
        try:
            group = frame.locator(selector)
            count = group.count()
            for index in range(min(count, 60)):
                editor = group.nth(index)
                meta = inspect_editor(editor, generic)
                records.append(dict(meta, frame=frame_index, index=index, generic=generic))
                if meta['usable']:
                    candidates.append(editor)
            if count > 60:
                records.append({'frame': frame_index, 'omitted': count - 60})
        except Exception as exc:
            records.append({'frame': frame_index, 'error_type': type(exc).__name__})
    return candidates, records


def find_editor(page, selectors):
    candidates, _ = collect_editors(page, selectors)
    if not candidates:
        candidates, _ = collect_editors(page, selectors, generic=True)
    if len(candidates) > 1:
        raise ComposerSelectionError('편집 가능한 GPT 입력 후보가 여러 개입니다. GPT 입력창 지정을 사용하세요.')
    return candidates[0] if candidates else None


def focused_editor(page):
    candidates = []
    for frame in chat_frames(page):
        handle = frame.evaluate_handle(FOCUSED_EDITOR)
        editor = handle.as_element()
        if editor is not None and inspect_editor(editor)['usable']:
            candidates.append(editor)
        else:
            handle.dispose()
    if len(candidates) != 1:
        for editor in candidates:
            editor.dispose()
        raise ComposerSelectionError('GPT 질문 입력창 안을 직접 클릭해 커서를 놓은 뒤 다시 지정하세요. 마우스를 올려놓기만 하면 등록되지 않습니다.')
    return candidates[0]


def location_kind(url):
    """Do not persist conversation IDs, OAuth parameters or URL fragments."""
    parsed = urlparse(url)
    if is_chat_url(url):
        return 'chatgpt.com / home' if parsed.path in ('', '/') else 'chatgpt.com / subpage'
    return 'other site'
