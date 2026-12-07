# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Shared subprocess helpers to suppress Windows console window popups."""

from __future__ import annotations

import os
import subprocess
from typing import Any

_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_PROCESS_GROUP = 0x00000200


def windows_no_window_kwargs(*, detached: bool = False) -> dict[str, Any]:
    """Return ``creationflags`` kwargs suppressing CMD popups on Windows, else ``{}``.

    ``DETACHED_PROCESS`` and ``CREATE_NO_WINDOW`` are mutually exclusive on Win32;
    detached daemons must use ``CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW``.
    """
    if os.name != "nt":
        return {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", _CREATE_NO_WINDOW)
    if detached:
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", _CREATE_NEW_PROCESS_GROUP)
    return {"creationflags": flags}
