"""providers/discovery.identify, exercised with a fake fetch.

No network, no execution: every probe goes through the injected callable,
which serves canned dicts, returns None (miss) or raises (offline).
"""
import json
import unittest

from providers.discovery import identify

BASE = 'http://127.0.0.1:8000'
PATHS = [BASE + '/status', BASE + '/api/version', BASE + '/api/tags', BASE + '/v1/models']

OFFLINE = {'engine': None, 'version': None, 'models': [], 'ready': False}


class FakeFetch:
    """Injected GET double: canned dict responses / raised errors per path."""

    def __init__(self, routes=None, errors=None):
        self.routes = dict(routes or {})
        self.errors = dict(errors or {})
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        for suffix, exc in self.errors.items():
            if url.endswith(suffix):
                raise exc
        for suffix, response in self.routes.items():
            if url.endswith(suffix):
                return response
        return None


def splash_status(**overrides):
    """A /status payload shaped like the real Splash schema (splash_provider.py)."""
    status = {
        'schema_version': 3,
        'version': '0.3.1',
        'ready': True,
        'instance': {'pid': 4242, 'model': 'qwen2.5-7b-instruct', 'started_at': 1767000000.0},
        'scheduler': {'decoding': 1, 'decode_batches_by_width': {}},
        'memory_governor': {'limit_bytes': 8 * 1024 ** 3, 'charged_bytes': 0},
        'memory_actual': {'current_bytes': 1024, 'peak_bytes': 2048},
    }
    status.update(overrides)
    return status


class SplashProbe(unittest.TestCase):
    def test_status_schema_identifies_splash_and_stops(self):
        fetch = FakeFetch({'/status': splash_status()})
        result = identify(BASE, fetch)
        self.assertEqual(result, {'engine': 'splash', 'version': '0.3.1',
                                  'models': ['qwen2.5-7b-instruct'], 'ready': True})
        self.assertEqual(fetch.calls, [BASE + '/status'])  # priority short-circuit

    def test_memory_governor_alone_confirms_splash(self):
        status = splash_status()
        del status['scheduler']
        fetch = FakeFetch({'/status': status})
        result = identify(BASE, fetch)
        self.assertEqual(result['engine'], 'splash')
        self.assertTrue(result['ready'])

    def test_missing_instance_is_not_splash(self):
        status = splash_status()
        del status['instance']
        fetch = FakeFetch({'/status': status})
        self.assertEqual(identify(BASE, fetch), OFFLINE)
        self.assertEqual(fetch.calls, PATHS)  # fell through, all probes missed

    def test_sparse_status_still_identifies(self):
        # Server-reported ready=False does not change identify() semantics:
        # ready says whether the upstream was identified, not server state.
        fetch = FakeFetch({'/status': {'instance': {'model': ''}, 'scheduler': {}, 'ready': False}})
        self.assertEqual(identify(BASE, fetch),
                         {'engine': 'splash', 'version': None, 'models': [], 'ready': True})


class OllamaProbe(unittest.TestCase):
    def test_version_and_tags_identify_ollama(self):
        fetch = FakeFetch({
            '/api/version': {'version': '0.5.7'},
            '/api/tags': {'models': [{'name': 'llama3:latest', 'size': 42,
                                      'details': {'quantization_level': 'Q8'}},
                                     {'name': 'qwen2:7b'}]},
        })
        result = identify(BASE, fetch)
        self.assertEqual(result['engine'], 'ollama')
        self.assertEqual(result['version'], '0.5.7')
        self.assertEqual(result['models'], ['llama3:latest', 'qwen2:7b'])
        self.assertTrue(result['ready'])
        self.assertEqual(fetch.calls[0], BASE + '/status')  # splash tried first

    def test_tags_without_version(self):
        fetch = FakeFetch({'/api/tags': {'models': [{'name': 'mistral:7b'}]}})
        self.assertEqual(identify(BASE, fetch),
                         {'engine': 'ollama', 'version': None,
                          'models': ['mistral:7b'], 'ready': True})

    def test_version_without_tags(self):
        fetch = FakeFetch({'/api/version': {'version': '0.4.0'},
                           '/api/tags': {'models': 'not-a-list'}})
        result = identify(BASE, fetch)
        self.assertEqual(result, OFFLINE)

    def test_empty_inventory_is_valid(self):
        fetch = FakeFetch({'/api/version': {'version': '0.5.7'}, '/api/tags': {'models': []}})
        result = identify(BASE, fetch)
        self.assertEqual(result['models'], [])
        self.assertTrue(result['ready'])

    def test_malformed_ollama_payloads_fall_through(self):
        fetch = FakeFetch({'/api/version': {'version': 7}, '/api/tags': ['nope']})
        self.assertEqual(identify(BASE, fetch), OFFLINE)
        self.assertEqual(fetch.calls, PATHS)


class OpenAICompatibleProbe(unittest.TestCase):
    def test_inventory_without_engine_name(self):
        # A generic /v1/models answers the inventory, not the product: no
        # speculative engine name is reported (contract: no invented engines).
        fetch = FakeFetch({'/v1/models': {'data': [{'id': 'gpt-oss-20b'},
                                                   {'id': 'llama-3-70b'}]}})
        self.assertEqual(identify(BASE, fetch),
                         {'engine': None, 'version': None,
                          'models': ['gpt-oss-20b', 'llama-3-70b'], 'ready': True})

    def test_empty_inventory_is_ready(self):
        fetch = FakeFetch({'/v1/models': {'data': []}})
        result = identify(BASE, fetch)
        self.assertEqual(result['models'], [])
        self.assertTrue(result['ready'])

    def test_malformed_entries_are_skipped_and_deduped(self):
        fetch = FakeFetch({'/v1/models': {'data': [{'id': 'a'}, {'nope': 1},
                                                    'b', None, {'id': 'a'}]}})
        self.assertEqual(identify(BASE, fetch)['models'], ['a', 'b'])

    def test_missing_data_misses(self):
        for payload in ({'objects': []}, {'data': 'x'}, []):
            fetch = FakeFetch({'/v1/models': payload})
            self.assertEqual(identify(BASE, fetch), OFFLINE)


class GracefulFailure(unittest.TestCase):
    def test_offline_every_probe_raises(self):
        err = OSError('connection refused')
        fetch = FakeFetch(errors=dict.fromkeys(('/status', '/api/version',
                                                '/api/tags', '/v1/models'), err))
        self.assertEqual(identify(BASE, fetch), OFFLINE)
        self.assertEqual(len(fetch.calls), 4)

    def test_none_everywhere_misses(self):
        fetch = FakeFetch()
        self.assertEqual(identify(BASE, fetch), OFFLINE)
        self.assertEqual(fetch.calls, PATHS)

    def test_partial_failures_still_find_a_live_probe(self):
        fetch = FakeFetch(
            routes={'/v1/models': {'data': [{'id': 'm1'}]}},
            errors={'/status': RuntimeError('boom'), '/api/tags': RuntimeError('boom')})
        self.assertEqual(identify(BASE, fetch),
                         {'engine': None, 'version': None, 'models': ['m1'], 'ready': True})

    def test_status_error_falls_through_to_ollama(self):
        fetch = FakeFetch(routes={'/api/version': {'version': '0.9.0'}, '/api/tags': {'models': []}},
                          errors={'/status': OSError('reset')})
        result = identify(BASE, fetch)
        self.assertEqual(result['engine'], 'ollama')
        self.assertEqual(result['version'], '0.9.0')

    def test_bad_upstream_never_calls_fetch(self):
        for upstream in ('', '   ', None, 123):
            fetch = FakeFetch(routes={'/status': splash_status()})
            self.assertEqual(identify(upstream, fetch), OFFLINE)
            self.assertEqual(fetch.calls, [])

    def test_trailing_slash_is_normalized(self):
        fetch = FakeFetch()
        identify(BASE + '/', fetch)
        self.assertEqual(fetch.calls[0], BASE + '/status')

    def test_fetch_must_be_callable(self):
        self.assertEqual(identify(BASE, 'not-callable'), OFFLINE)

    def test_result_is_json_safe_with_exact_keys(self):
        fetch = FakeFetch({'/api/version': {'version': '1.0'},
                           '/api/tags': {'models': [{'name': 'm'}]}})
        result = identify(BASE, fetch)
        self.assertEqual(sorted(result), ['engine', 'models', 'ready', 'version'])
        self.assertEqual(json.loads(json.dumps(result)), result)


if __name__ == '__main__':
    unittest.main()
