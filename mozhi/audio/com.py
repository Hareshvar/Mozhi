"""COM set-up for worker threads (Windows audio session and endpoint calls need it)."""

from __future__ import annotations

from contextlib import contextmanager


@contextmanager
def com_initialized():
    """Initialise COM on this thread for the block, if it isn't already.

    Importing comtypes initialises COM (single-threaded) on the importing
    thread, so a worker that imported it first is already set up, and asking
    for another mode fails with RPC_E_CHANGED_MODE. That is fine: the audio
    calls work in either mode.
    """
    import comtypes

    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        owned = True
    except OSError:
        owned = False
    try:
        yield
    finally:
        if owned:
            comtypes.CoUninitialize()
