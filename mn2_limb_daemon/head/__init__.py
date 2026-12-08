"""Head controller package — localhost control plane for MN2 limbs."""

from mn2_limb_daemon.head.controller import ControllerApp, run_controller

__all__ = ["ControllerApp", "run_controller"]
