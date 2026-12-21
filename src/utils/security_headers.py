"""Re-export vidgenerator util module for Flask route imports."""
from src.utils._vidgenerator_shim import export_vidgenerator_util

export_vidgenerator_util('security_headers', globals())
