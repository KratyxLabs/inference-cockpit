import unittest
from unittest.mock import patch
from providers.ollama_provider import OllamaProvider


class Servers(unittest.TestCase):
    def test_ollama_only_loads_status(self):
        provider = OllamaProvider()
        payload = {'/api/version': {'version':'test'}, '/api/tags': {'models':[{'name':'testing','size':42,'details':{'quantization_level':'Q8'},'private':'ignore'}]}, '/api/ps': {'models':[{'name':'testing','size_vram':24}]}}
        with patch.object(provider, '_get', side_effect=payload.__getitem__):
            result=provider.collect()
        self.assertTrue(result['ready'])
        self.assertEqual(result['models'][0]['loaded'], True)
        self.assertEqual(result['models'][0]['vram_bytes'],24)
        self.assertNotIn('private',str(result))

    def test_offline_is_not_idle(self):
        provider=OllamaProvider()
        with patch.object(provider,'_get',side_effect=TimeoutError()):
            self.assertIn('error',provider.collect())
