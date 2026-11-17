"""Fixed upload operation: private per-transfer directory, offsets and digest."""
import base64
import hashlib
from pathlib import Path
from .budget import check_stop
from .protocol import new_id


def upload_bytes(transport, data, name, folder, stop):
    ident = new_id()
    digest = hashlib.sha256(data).hexdigest()
    remote = None
    for offset in range(0, max(1, len(data)), 48000):
        check_stop(stop)
        payload = {'upload': True, 'id': ident, 'name': name,
                   'offset': offset, 'size': len(data), 'sha256': digest,
                   'data': base64.b64encode(data[offset:offset + 48000]).decode('ascii')}
        result = transport.invoke(payload, Path(folder) / str(offset), stop, 30)
        end = min(offset + 48000, len(data))
        if (not isinstance(result, dict) or result.get('id') != ident
                or result.get('offset') != end or result.get('sha256') != digest
                or result.get('complete') is not (end == len(data))
                or not isinstance(result.get('path'), str)
                or not result['path'].startswith('/')
                or (remote is not None and result['path'] != remote)):
            raise ValueError('파일 전송 응답을 검증하지 못했습니다. 자동 재시도하지 않습니다.')
        remote = result['path']
    return {'path': remote, 'sha256': digest, 'bytes': len(data)}
