"""Parse the target explicitly copied from a Dreamhack instance page."""

from html import unescape
import re


_HOST_TOKEN = r'[a-z0-9_.-]+\.dreamhack\.games'
_HOST = re.compile(
    r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+dreamhack\.games', re.I)
_HOST_OCCURRENCE = re.compile(
    rf'(?<![a-z0-9_.-])({_HOST_TOKEN})(?![a-z0-9_.-])', re.I)
_ENDPOINT = re.compile(
    rf'(?<![a-z0-9_.-])({_HOST_TOKEN}):(\d+)(?=[/\s)>\]?#가-힣]|$)', re.I)
_NETCAT = re.compile(
    rf'\bnc[ \t]+({_HOST_TOKEN})[ \t]+(\d+)(?=\s|$)', re.I)
_SPACE_ENDPOINT = re.compile(
    rf'(?<![a-z0-9_.-])({_HOST_TOKEN})[ \t]+(\d+)(?=\s|$)', re.I)
_LABEL_HOST = re.compile(r'\bHost[ \t]*:[ \t]*([^\s]+)', re.I)
_LABEL_PORT = re.compile(r'\bPort[ \t]*:[ \t]*([^\s]+)', re.I)


def _port(value):
    if not value.isdecimal() or not 1 <= int(value) <= 65535:
        raise ValueError('외부 Port는 1~65535 사이의 숫자여야 합니다.')
    return int(value)


def _host(value):
    name = value.lower()
    if len(name) > 253 or not _HOST.fullmatch(name):
        raise ValueError('Dreamhack Host를 확인해 주세요. 현재 인스턴스에서 복사한 주소가 필요합니다.')
    return name


def parse_target(raw):
    """Return one canonical host:external-port without DNS or model inference.

    Accepts a direct endpoint, a host followed by a port, or the
    Host/Port/nc/URL text copied from a problem. The mapped container port
    is deliberately ignored.
    """
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 4000:
        raise ValueError('현재 인스턴스의 Host와 외부 Port를 입력해 주세요.')
    text = unescape(raw).replace('**', '').replace('`', '').strip()
    hosts = {_host(match.group(1)) for match in _HOST_OCCURRENCE.finditer(text)}
    ports = set()

    for match in _LABEL_HOST.finditer(text):
        labelled_host = match.group(1).rstrip(',)]}>')
        hosts.add(_host(labelled_host))

    for match in _LABEL_PORT.finditer(text):
        labelled_port = match.group(1).split('/', 1)[0]
        ports.add(_port(labelled_port))

    for pattern in (_ENDPOINT, _NETCAT, _SPACE_ENDPOINT):
        for match in pattern.finditer(text):
            hosts.add(_host(match.group(1)))
            ports.add(_port(match.group(2)))

    if len(hosts) > 1:
        raise ValueError('서로 다른 Dreamhack Host가 있습니다. 현재 인스턴스 한 개만 입력해 주세요.')
    if len(ports) > 1:
        raise ValueError('외부 Port가 서로 다릅니다. 현재 인스턴스 한 개만 입력해 주세요.')
    if not hosts:
        raise ValueError('Dreamhack Host를 찾을 수 없습니다. 현재 인스턴스의 Host를 복사해 주세요.')
    if not ports:
        raise ValueError('외부 Port를 찾을 수 없습니다. 현재 인스턴스의 Port를 복사해 주세요.')
    return f'{hosts.pop()}:{ports.pop()}'
