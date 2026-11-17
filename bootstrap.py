"""Install dependencies only when the requirements content changes."""
import hashlib
import subprocess
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    requirements = root / 'requirements.txt'
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    stamp = Path(sys.prefix) / 'jev-dependencies.sha256'
    if stamp.exists() and stamp.read_text().strip() == digest:
        return 0
    result = subprocess.run([sys.executable, '-m', 'pip', 'install', '-r', str(requirements)], cwd=root)
    if result.returncode:
        return result.returncode
    stamp.write_text(digest)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
