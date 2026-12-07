"""KLayout Vertical Agent Channel plugin (v3)."""

from __future__ import annotations

__all__ = ["start", "stop"]
__version__ = "0.3.0"


def start() -> None:
    from .dock import start as _start

    _start()


def stop() -> None:
    from .dock import stop as _stop

    _stop()
