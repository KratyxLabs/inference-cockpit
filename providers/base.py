"""Provider interface for inference-server monitoring.

This module defines the seam between the dashboard (UI + HTTP server) and the
specific inference server being monitored. Today only Splash is implemented
(`splash_provider.py`), but the interface is deliberately generic so additional
providers (oMLX, vLLM, llama.cpp, ...) can be added later without touching the
dashboard.

A provider's job is to answer one question: given the server's raw state, what
normalized data does the dashboard need to render? Everything server-specific
(Prometheus metric names, /status JSON shape, counter-reset semantics) lives
behind this boundary.
"""
from abc import ABC, abstractmethod


class InferenceServerProvider(ABC):
    """Base class for inference-server data providers.

    Subclasses translate a specific server's native status/metrics into the
    normalized `data` dict that the dashboard renders. The dashboard must not
    contain any server-specific parsing — that belongs here.
    """

    #: Human-readable name of the server type (e.g. "splash").
    name = "abstract"
    supported = frozenset()

    def capabilities(self, read_only=False):
        """Explicit adapter support, filtered by policy, not live readiness."""
        allowed = self.supported
        if read_only:
            allowed = allowed.intersection({'inventory', 'telemetry'})
        return sorted(allowed)

    @abstractmethod
    def collect(self):
        """Fetch and normalize the server's current state.

        Returns a dict of normalized metrics the dashboard renders. Keys are
        stable across providers so the UI does not need to know which server
        is behind them. Implementations should return {'error': '...'} (or
        raise) when the server is unreachable, rather than partial data.

        The returned dict is expected to include, at minimum:
          - token_metrics: {prompt_tokens, output_tokens, cached_tokens, ...}
          - cache_hit_rate: float (percent)
          - requests_completed / requests_submitted / ...: int
          - mem_current_gb / mem_peak_gb / gov_limit_gb: float
          - model: str (served model id)
          - models: list of {id, ...}
          - ready: bool
        Individual providers may add more keys; the dashboard tolerates missing
        keys by rendering placeholders.
        """
        raise NotImplementedError

    def healthcheck(self):
        """Return True if the underlying server is reachable.

        Default implementation just attempts a collect() and checks for an
        'error' key. Providers may override for a cheaper probe.
        """
        try:
            data = self.collect()
            return not data.get('error')
        except Exception:
            return False