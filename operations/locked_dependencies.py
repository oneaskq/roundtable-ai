"""Fast, offline startup check. Install only when a pinned package changed."""
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def up_to_date():
    lock = Path(__file__).resolve().parents[1] / 'requirements.lock'
    for line in lock.read_text(encoding='utf-8').splitlines():
        spec = line.partition('#')[0].strip()
        if not spec:
            continue
        name, _, expected = spec.partition('==')
        try:
            if version(name) != expected:
                return False
        except PackageNotFoundError:
            return False
    return True


if __name__ == '__main__':
    raise SystemExit(0 if up_to_date() else 1)
