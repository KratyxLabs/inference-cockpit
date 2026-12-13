"""Persisted dashboard settings (currently: the inference server's URL).

Stored as JSON next to the usage history so it survives dashboard restarts.
Precedence for the upstream URL: saved setting > SPLASH_UPSTREAM env var >
http://127.0.0.1:8000.
"""
import json
import os
import re
import threading
from urllib.parse import urlsplit

SETTINGS_PATH = os.path.expanduser('~/.omlx/staging/cockpit-settings.json')
DEFAULT_UPSTREAM = 'http://127.0.0.1:8000'

_HOSTNAME_RE = re.compile(r'^[A-Za-z0-9.-]+$|^[0-9A-Fa-f:]+$')
_lock = threading.Lock()


def normalize_upstream(value):
    """Validate a server URL and return it as scheme://host:port.

    Accepts a bare port ("8001") as shorthand for http://127.0.0.1:PORT.
    Raises ValueError for anything that is not a plain http(s) host and port,
    so the value is always safe to embed in the page and to request.
    """
    if not isinstance(value, str):
        raise ValueError('Server URL must be a string')
    value = value.strip().rstrip('/')
    if value.isdigit():
        value = f'http://127.0.0.1:{value}'
    elif '://' not in value:
        value = f'http://{value}'
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https'):
        raise ValueError('Server URL must start with http:// or https://')
    if parts.username or parts.password or parts.path or parts.query or parts.fragment:
        raise ValueError('Server URL must be just a host and port, e.g. http://127.0.0.1:8000')
    host = parts.hostname
    if not host or not _HOSTNAME_RE.match(host):
        raise ValueError('Server URL has an invalid host')
    try:
        port = parts.port or (443 if parts.scheme == 'https' else 80)
    except ValueError:
        raise ValueError('Server URL has an invalid port')
    if not 1 <= port <= 65535:
        raise ValueError('Server URL has an invalid port')
    shown_host = f'[{host}]' if ':' in host else host
    return f'{parts.scheme}://{shown_host}:{port}'


def _load():
    try:
        with open(SETTINGS_PATH, 'r') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def initial_upstream():
    """The upstream to start with: saved setting, else env var, else default."""
    saved = _load().get('upstream')
    for candidate in (saved, os.environ.get('SPLASH_UPSTREAM'), DEFAULT_UPSTREAM):
        if candidate:
            try:
                return normalize_upstream(candidate)
            except ValueError:
                continue
    return DEFAULT_UPSTREAM


def save_upstream(value):
    """Validate, persist and return the normalized upstream URL."""
    upstream = normalize_upstream(value)
    with _lock:
        data = _load()
        data['upstream'] = upstream
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        tmp = SETTINGS_PATH + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    return upstream
