"""Identify the inference engine behind the configured upstream.

`identify(upstream, fetch)` probes ONLY the configured upstream, in priority
order, through the caller-injected `fetch(full_url)` callable (GET only —
this module performs no I/O, spawns nothing, and never touches the network
itself):

  1. ``{upstream}/status`` — Splash schema: an ``instance`` entry plus a
     ``scheduler`` or ``memory_governor`` entry (see splash_provider.py).
  2. ``{upstream}/api/version`` and ``{upstream}/api/tags`` — Ollama
     (see ollama_provider.py).
  3. ``{upstream}/v1/models`` — generic OpenAI-compatible inventory.

Returns a JSON-safe dict::

    {'engine': str | None, 'version': str | None, 'models': list[str], 'ready': bool}

`fetch` returns a decoded JSON dict, ``None`` for a miss, or raises on
transport failure; every failure mode degrades to a miss and ``identify``
never raises. ``ready`` is True when a known schema answered — i.e. the
upstream was identified — and does not mirror the server's own readiness
flag.

Engine names are only reported when a schema-specific probe confirms them
('splash', 'ollama' — the registered provider names). A generic
OpenAI-compatible inventory leaves ``engine`` as ``None`` rather than
speculating about the product behind it.
"""

STATUS_PATH = '/status'
VERSION_PATH = '/api/version'
TAGS_PATH = '/api/tags'
MODELS_PATH = '/v1/models'

SPLASH = 'splash'
OLLAMA = 'ollama'

# Keys tried, in order, to pull a model name out of a list entry (Ollama
# tags use 'name', OpenAI-compatible inventories use 'id').
_MODEL_KEYS = ('name', 'model', 'id')


def identify(upstream, fetch):
    """Identify the engine served at ``upstream`` via the injected ``fetch``.

    ``upstream`` is a base URL (e.g. 'http://127.0.0.1:8000'); probes are
    plain GETs to fixed paths below it. Probing stops at the first engine
    confirmed (Splash > Ollama > generic OpenAI-compatible). Never raises.
    """
    result = {'engine': None, 'version': None, 'models': [], 'ready': False}
    base = _base_url(upstream)
    if not base or not callable(fetch):
        return result

    # Priority 1: Splash /status.
    splash = _splash_result(_probe(fetch, base + STATUS_PATH))
    if splash is not None:
        result['engine'], result['version'], result['models'] = splash
        result['ready'] = True
        return result

    # Priority 2: Ollama /api/version + /api/tags (version alone is ambiguous).
    version = _ollama_version(_probe(fetch, base + VERSION_PATH))
    models = _ollama_models(_probe(fetch, base + TAGS_PATH))
    if models is not None:
        result['engine'] = OLLAMA
        result['version'] = version
        result['models'] = models if models is not None else []
        result['ready'] = True
        return result

    # Priority 3: generic OpenAI-compatible inventory (engine stays None).
    inventory = _openai_models(_probe(fetch, base + MODELS_PATH))
    if inventory is not None:
        result['models'] = inventory
        result['ready'] = True
    return result


# ---- probe plumbing ---------------------------------------------------------

def _base_url(upstream):
    """Normalize the configured upstream, or '' when it is unusable."""
    if not isinstance(upstream, str):
        return ''
    return upstream.strip().rstrip('/')


def _probe(fetch, url):
    """GET ``url`` through ``fetch``; return its JSON dict, or None on any miss."""
    try:
        payload = fetch(url)
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def _text(value):
    """``value`` when it is a non-empty string, else None (no coercion)."""
    return value if isinstance(value, str) and value else None


def _model_names(entries):
    """Pull model names from a list of strings or name-bearing dicts."""
    if not isinstance(entries, list):
        return []
    names = []
    for entry in entries:
        name = entry if isinstance(entry, str) else None
        if name is None and isinstance(entry, dict):
            for key in _MODEL_KEYS:
                name = _text(entry.get(key))
                if name:
                    break
        if name and name not in names:
            names.append(name)
    return names


# ---- schema detectors -------------------------------------------------------

def _splash_result(status):
    """(engine, version, models) when ``status`` matches the Splash schema."""
    if not isinstance(status, dict) or not isinstance(status.get('instance'), dict):
        return None
    if not any(isinstance(status.get(k), dict) for k in ('scheduler','memory_governor')):
        return None
    instance = status.get('instance')
    instance = instance if isinstance(instance, dict) else {}
    models = _model_names(status.get('models'))
    if not models:
        served = _text(instance.get('model'))
        models = [served] if served else []
    return SPLASH, _text(status.get('version')), models


def _ollama_version(payload):
    """Version string when /api/version confirms Ollama, else None."""
    if not isinstance(payload, dict):
        return None
    return _text(payload.get('version'))


def _ollama_models(payload):
    """Model names when /api/tags answers with a list, else None (miss)."""
    if not isinstance(payload, dict) or not isinstance(payload.get('models'), list):
        return None
    return _model_names(payload['models'])


def _openai_models(payload):
    """Model ids when /v1/models answers with a data list, else None (miss)."""
    if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
        return None
    return _model_names(payload['data'])
