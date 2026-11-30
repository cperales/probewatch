# SPDX-License-Identifier: AGPL-3.0-or-later
"""Verbose trace sink shared by the SPP modules.

Every layer logs through `log()`; `-v` calls `set_verbose(True)` once, so no module has to
import another one only to print its trace. This is a trace, not a logging framework: one
line per frame, on stdout, only when asked.
"""

from __future__ import annotations

_VERBOSE = False


def set_verbose(enabled: bool) -> None:
    """Turn the per-frame trace on or off."""
    global _VERBOSE
    _VERBOSE = enabled


def is_verbose() -> bool:
    """True when `-v` asked for the per-frame trace."""
    return _VERBOSE


def log(*args: object) -> None:
    """Print one trace line, if verbose mode is on."""
    if _VERBOSE:
        print(f"   · {' '.join(map(str, args))}")
