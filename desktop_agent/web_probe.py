"""Read-only remote probe run by the pinned Kali SSH account.

The caller passes one HTTPS origin. No secret, row value, or client key is
printed. Redirects stay on that origin (or the discovered Supabase host).
"""
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


class SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if (urllib.parse.urlsplit(newurl).scheme != 'https' or
                urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname):
            raise ValueError('cross-host redirect blocked')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


opener = urllib.request.build_opener(SameHostRedirect())


def read(url, headers=None, limit=900_000):
    req = urllib.request.Request(url, headers=headers or {'User-Agent': 'CTF-Agent-ReadOnly/1.0'})
    try:
        with opener.open(req, timeout=12) as response:
            data = response.read(limit + 1)
            return response.status, data[:limit], len(data) > limit
    except urllib.error.HTTPError as exc:
        exc.read(512)  # Consume a small error body; never expose its contents.
        return exc.code, b'', False


def main(origin):
    if (urllib.parse.urlsplit(origin).scheme != 'https' or
            not urllib.parse.urlsplit(origin).hostname):
        raise ValueError('HTTPS origin required')
    result = {'origin': origin, 'page_status': None, 'supabase_discovered': False,
              'database_checks': [], 'errors': []}
    try:
        status, body, clipped = read(origin)
        result['page_status'] = status
        if status != 200 or clipped:
            result['errors'].append('page_unavailable_or_too_large')
            return result
        html = body.decode('utf-8', 'replace')
        assets = re.findall(r'<script\b[^>]*\bsrc=["\']([^"\']+\.js(?:\?[^"\']*)?)["\']', html, re.I)
        scripts = []
        for src in assets[:3]:
            url = urllib.parse.urljoin(origin + '/', src)
            if urllib.parse.urlsplit(url).hostname != urllib.parse.urlsplit(origin).hostname:
                continue
            code, content, too_large = read(url, limit=2_000_000)
            if code == 200 and not too_large:
                scripts.append(content.decode('utf-8', 'replace'))
        combined = '\n'.join(scripts)
        # Candidate names only. This is passive source inspection; no unknown
        # endpoint or RPC is invoked because even GET can have side effects.
        result['same_origin_api_candidates'] = sorted(set(re.findall(
            r'/api/[A-Za-z0-9_-]{2,80}', combined)))[:30]
        result['supabase_function_candidates'] = sorted(set(re.findall(
            r'\.functions\.invoke\(["\']([A-Za-z0-9_-]{2,80})["\']', combined)))[:30]
        result['table_name_candidates'] = sorted(set(re.findall(
            r'\.from\(["\']([A-Za-z0-9_-]{2,80})["\']', combined)))[:30]
        host_match = re.search(r'https://[a-z0-9-]+\.supabase\.co', combined)
        key_match = (re.search(r'sb_publishable_[A-Za-z0-9_-]{15,}', combined)
                     or re.search(r'eyJ[A-Za-z0-9_-]{30,}\.[A-Za-z0-9_-]{30,}\.[A-Za-z0-9_-]{20,}', combined))
        result['assets_checked'] = len(scripts)
        result['supabase_discovered'] = bool(host_match)
        result['public_client_key_found'] = bool(key_match)
        if not host_match or not key_match:
            return result
        host, key = host_match.group(), key_match.group()
        result['supabase_host'] = urllib.parse.urlsplit(host).hostname
        headers = {'apikey': key, 'Authorization': 'Bearer ' + key,
                   'Accept': 'application/json', 'User-Agent': 'CTF-Agent-ReadOnly/1.0'}
        for table in ('captcha_sessions', 'captcha_pointer_batches', 'captcha_attempts'):
            url = host + '/rest/v1/' + table + '?select=id&limit=1'
            try:
                code, body, clipped = read(url, headers, 4096)
                row = {'table': table, 'http_status': code, 'row_exposed': False}
                if code == 200 and not clipped:
                    parsed = json.loads(body)
                    row['row_exposed'] = isinstance(parsed, list) and len(parsed) > 0
                    row['empty_or_denied'] = isinstance(parsed, list) and not parsed
                result['database_checks'].append(row)
            except (ValueError, urllib.error.URLError, TimeoutError, OSError) as exc:
                result['database_checks'].append({'table': table, 'error_type': type(exc).__name__})
    except (ValueError, urllib.error.URLError, TimeoutError, OSError) as exc:
        result['errors'].append(type(exc).__name__)
    return result


if __name__ == '__main__':
    print(json.dumps(main(sys.argv[1]), ensure_ascii=False))
