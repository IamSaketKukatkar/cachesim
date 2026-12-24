"""cachesim: cache eviction policies written from their papers, plus a trace simulator."""

from cachesim.cache import Cache, ThreadSafeCache
from cachesim.policies import POLICY_NAMES, make_policy

__version__ = "0.1.0"

__all__ = ["Cache", "ThreadSafeCache", "POLICY_NAMES", "make_policy", "__version__"]
