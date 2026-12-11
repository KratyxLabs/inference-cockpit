"""Inference-server providers.

Each provider translates a specific server's native state into the normalized
data dict the dashboard renders. Add new servers by implementing
`InferenceServerProvider` (see base.py) and registering it in get_provider().
"""
from providers.base import InferenceServerProvider
from providers.splash_provider import SplashProvider, get_provider

__all__ = ['InferenceServerProvider', 'SplashProvider', 'get_provider']