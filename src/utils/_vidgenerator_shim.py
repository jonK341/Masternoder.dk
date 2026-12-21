"""Load a vidgenerator util module under the src.utils package name."""
from __future__ import annotations

import importlib.util
import os
from types import ModuleType

_UTILS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "vidgenerator",
    "src",
    "utils",
)


def load_vidgenerator_util(module_name: str) -> ModuleType:
    path = os.path.join(_UTILS_DIR, module_name + ".py")
    spec = importlib.util.spec_from_file_location("src.utils." + module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError("Could not load vidgenerator util: " + module_name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def export_vidgenerator_util(module_name: str, namespace: dict) -> None:
    module = load_vidgenerator_util(module_name)
    for key, value in vars(module).items():
        if key.startswith("_"):
            continue
        namespace[key] = value
