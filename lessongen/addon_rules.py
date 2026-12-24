# SPDX-License-Identifier: GPL-3.0-or-later
"""The add-on's own lesson rules, imported without Blender.

addon/__init__.py imports bpy, so the lesson package is loaded through a
stand-in parent package. Only bpy-free modules (loader, checks, video,
models, errors, ui.highlight_targets) are used.
"""
import importlib
import sys
from pathlib import Path
from types import ModuleType

ADDON = Path(__file__).resolve().parent.parent / "addon"
_PACKAGE = "_blendermentor_rules"


def _module(name):
    if _PACKAGE not in sys.modules:
        package = ModuleType(_PACKAGE)
        package.__path__ = [str(ADDON)]
        sys.modules[_PACKAGE] = package
    return importlib.import_module(f"{_PACKAGE}.{name}")


loader = _module("lesson.loader")
checks = _module("lesson.checks")
video = _module("lesson.video")
errors = _module("lesson.errors")
