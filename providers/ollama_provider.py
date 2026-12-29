"""Local Ollama inventory. Never loads models or sends prompts."""
import json
import urllib.request
from .base import InferenceServerProvider


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class OllamaProvider(InferenceServerProvider):
    name = 'ollama'
    supported = frozenset({'inventory'})
    def __init__(self):
        import os
        if __package__ == 'providers':
            from settings import normalize_upstream
        else:
            from ..settings import normalize_upstream
        self.upstream = normalize_upstream(os.getenv('COCKPIT_OLLAMA_URL', 'http://127.0.0.1:11434'))

    def _get(self, path):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(self.upstream + path, timeout=2) as response:
            return json.loads(response.read(2 * 1024 * 1024))

    def collect(self):
        try:
            version = self._get('/api/version')['version']
            installed = {r['name']:r for r in self._get('/api/tags')['models']}
            loaded = {r['name']:r for r in self._get('/api/ps')['models']}
            models = []
            for name in sorted(set(installed) | set(loaded)):
                disk, runtime = installed.get(name, {}), loaded.get(name, {})
                details = disk.get('details') or runtime.get('details') or {}
                models.append(dict(name=name, size_bytes=disk.get('size'), loaded=name in loaded,
                                   vram_bytes=runtime.get('size_vram'), quant=details.get('quantization_level'),
                                   parameters=details.get('parameter_size')))
            return dict(name=self.name, ready=True, engine_version=version, models=models)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return dict(name=self.name, ready=False, error='Ollama inventory unavailable')
