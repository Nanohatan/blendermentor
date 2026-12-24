# SPDX-License-Identifier: GPL-3.0-or-later
"""The process-wide lesson session.

Shared by the HTTP server (request threads) and the Blender UI (main thread).
This module must not import bpy: the server and tests depend on it, not on
the UI. The UI learns about changes by watching session.revision from a
main-thread timer (see navigator.register).
"""
from .session import Session

session = Session()
