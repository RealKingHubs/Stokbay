"""Load the project's local .env file without overriding platform settings."""
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent


def load_dotenv(path=None):
    """Load simple KEY=value entries; existing process values take precedence."""
    source = Path(path) if path else ROOT / '.env'
    try:
        lines = source.read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        value = line.strip()
        if not value or value.startswith('#') or '=' not in value:
            continue
        key, raw = value.split('=', 1)
        key, raw = key.strip(), raw.strip()
        if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
            if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
                raw = raw[1:-1]
            os.environ.setdefault(key, raw)


load_dotenv()
