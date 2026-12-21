"""Re-export vidgenerator util module for Flask route imports."""
from src.utils._vidgenerator_shim import export_vidgenerator_util

export_vidgenerator_util("rate_limiter", globals())

_original_rate_limit = rate_limit


def rate_limit(endpoint=None):
    """Accept both @rate_limit and @rate_limit() call styles."""
    if callable(endpoint):
        return _original_rate_limit()(endpoint)
    return _original_rate_limit(endpoint)
