"""Bounded, read-only GitHub references for a user-named CTF challenge.

Repository text is untrusted observation. This module neither installs tools
nor executes code found in a repository.
"""
import base64
import binascii
import json
import re
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


API = 'https://api.github.com'
_REPO_URL = re.compile(r'https://github\.com/[\w.-]+/[\w.-]+\Z')
_TEXT_SUFFIXES = ('.md', '.markdown', '.rst', '.txt')
_STOP_WORDS = {'ctf', 'dreamhack', 'tryhackme', 'flag', 'file', 'files',
               'writeup', 'writeups', 'pwn', 'pwnable', 'web', 'rev',
               'reverse', 'reversing', 'find', 'solve', 'please', 'problem',
               'the', 'of', 'ty', '파일을', '파일', '문제', '찾아줘', '해줘', '분석'}


def _get_json(path):
    request = Request(API + path, headers={
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'CTF-Agent-Research/1.0',
        'X-GitHub-Api-Version': '2022-11-28',
    })
    with urlopen(request, timeout=8) as response:
        destination = urlsplit(response.url)
        if destination.scheme != 'https' or destination.hostname != 'api.github.com':
            raise ValueError('GitHub API 외부로 이동했습니다.')
        raw = response.read(100_001)
    if len(raw) > 100_000:
        raise ValueError('GitHub 응답 크기 제한 초과')
    return json.loads(raw)


def _terms(value):
    """Use a few plain title terms, never an arbitrary URL or query operator."""
    if not isinstance(value, str):
        return []
    without_urls = re.sub(r'https?://\S+', '', value[:160], flags=re.I)
    words = re.findall(r'[A-Za-z0-9가-힣]{2,}', without_urls)
    return [word for word in words if word.lower() not in _STOP_WORDS][:4]


def _excerpt(content, terms, limit=5000):
    """Show the matching section even when a long README has an index first."""
    if not content:
        return '', False
    lowered = content.casefold()
    positions = [lowered.find(term.casefold()) for term in terms]
    positions = [position for position in positions if position >= 0]
    if not positions:
        return content[:min(limit, 1200)], False
    start = max(0, min(positions) - min(600, limit // 5))
    end = min(len(content), start + limit)
    return content[start:end], True


def _decoded_text(data):
    if data.get('encoding') != 'base64' or not isinstance(data.get('content'), str):
        return ''
    encoded = data['content']
    if len(encoded) > 90_000:
        return ''
    try:
        return base64.b64decode(encoded).decode('utf-8', errors='replace')
    except (ValueError, TypeError, binascii.Error):
        return ''


def _repository_document(owner_repo, branch, terms):
    """Read one title-matching text file from a small repository tree."""
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', owner_repo):
        return None
    if not isinstance(branch, str) or not branch or len(branch) > 100:
        return None
    tree = _get_json('/repos/' + owner_repo + '/git/trees/' + quote(branch, safe='') + '?recursive=1')
    if tree.get('truncated') or not isinstance(tree.get('tree'), list):
        return None
    normalized_terms = [re.sub(r'[^a-z0-9]', '', term.casefold()) for term in terms]
    candidates = []
    for entry in tree['tree'][:1200]:
        if not isinstance(entry, dict) or entry.get('type') != 'blob':
            continue
        path = entry.get('path')
        if (not isinstance(path, str) or not path.lower().endswith(_TEXT_SUFFIXES)
                or len(path) > 240 or path.startswith('/') or '..' in path.split('/')
                or not isinstance(entry.get('size'), int) or entry['size'] > 80_000):
            continue
        normalized_path = re.sub(r'[^a-z0-9]', '', path.casefold())
        if any(term and term in normalized_path for term in normalized_terms):
            candidates.append((len(path), path))
    if not candidates:
        return None
    path = min(candidates)[1]
    data = _get_json('/repos/' + owner_repo + '/contents/' + quote(path, safe='/')
                     + '?ref=' + quote(branch, safe=''))
    content = _decoded_text(data)
    if not content:
        return None
    excerpt, matched = _excerpt(content, terms[:1])
    source = data.get('html_url')
    prefix = 'https://github.com/' + owner_repo + '/blob/'
    if not isinstance(source, str) or not source.startswith(prefix):
        return None
    return {'document_path': path, 'document_source': source,
            'document_excerpt': excerpt, 'document_match': matched}


def search_github(challenge, focus=None):
    """Return short, sourced references; optional focus narrows a later search.

    A result from a category or technique search is explicitly marked general.
    The caller must compare it with current challenge files and live output.
    """
    terms = _terms(challenge)
    if not terms:
        return []
    title = ' '.join(terms[:2])
    focus_terms = _terms(focus)
    if focus_terms:
        technique = ' '.join(focus_terms[:3])
        queries = [(title + ' ' + technique + ' in:name,description,readme', 'challenge'),
                   (technique + ' ctf in:name,description,readme', 'general')]
    else:
        queries = [(title + ' dreamhack in:name,description,readme', 'challenge'),
                   (title + ' in:name,description,readme', 'challenge')]
        category = ('pwn' if re.search(r'\bpwn(?:able)?\b', challenge, re.I) else
                    'web' if re.search(r'\bweb\b', challenge, re.I) else
                    'rev' if re.search(r'\brev(?:ersing)?\b', challenge, re.I) else 'ctf')
        queries.append(('dreamhack ' + category + ' writeup in:readme', 'general'))
    items = []
    match_kind = 'general'
    for query, kind in queries:
        data = _get_json('/search/repositories?q=' + quote(query) + '&per_page=5')
        if isinstance(data, dict) and isinstance(data.get('items'), list) and data['items']:
            items = data['items']
            match_kind = kind
            break
    found = []
    for item in items[:3 if match_kind == 'general' else 5]:
        if not isinstance(item, dict):
            continue
        url = item.get('html_url', '')
        if not isinstance(url, str) or not _REPO_URL.fullmatch(url):
            continue
        owner_repo = url.removeprefix('https://github.com/')
        row = {'source': url, 'name': str(item.get('full_name', ''))[:160],
               'description': str(item.get('description') or '')[:500 if match_kind == 'challenge' else 220],
               'reference_status': 'untrusted_public_reference', 'match_kind': match_kind}
        if len(found) < 2 and (match_kind == 'challenge' or focus_terms):
            try:
                readme = _get_json('/repos/' + owner_repo + '/readme')
                content = _decoded_text(readme)
                if content:
                    keywords = terms[:1] if match_kind == 'challenge' else focus_terms[:1]
                    excerpt, matched = _excerpt(content, keywords,
                                                limit=5000 if match_kind == 'challenge' else 900)
                    if match_kind == 'general' and len(focus_terms) > 1:
                        matched = matched and focus_terms[1].casefold() in excerpt.casefold()
                    row['readme_match'] = matched
                    if matched:
                        row['readme_excerpt'] = excerpt
                        source = readme.get('html_url')
                        if isinstance(source, str) and source.startswith(url + '/blob/'):
                            row['readme_source'] = source
                branch = item.get('default_branch')
                if branch and match_kind == 'challenge':
                    document = _repository_document(owner_repo, branch, terms)
                    if document:
                        row.update(document)
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                pass
        if match_kind == 'challenge':
            key = terms[0].casefold()
            evidence = []
            if key in row['name'].casefold():
                evidence.append('repository_name')
            if key in row['description'].casefold():
                evidence.append('description')
            if row.get('readme_match'):
                evidence.append('readme')
            if row.get('document_match'):
                evidence.append('document')
            row['match_evidence'] = evidence
            if not evidence:
                row['match_kind'] = 'general'
                row['description'] = row['description'][:220]
        found.append(row)
    return found[:3] if all(row['match_kind'] == 'general' for row in found) else found
