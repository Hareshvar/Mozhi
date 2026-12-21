"""Mozhi entry point: sets up config and logging, then opens the UI.

Two windows (Architecture.md §10.3):
- Main window, 1280 x 800: Setup guide, Before the call, After the call, History,
  Settings.
- Compact live-call window, 380 x 640, always on top, opened when a call
  starts. The main window hides during the call and comes back after.
"""

from __future__ import annotations

import argparse
import logging
import threading
from pathlib import Path

from mozhi import __version__, config
from mozhi.logging_setup import setup_logging

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent / "ui" / "web"
MAIN_SIZE = (1280, 800)
LIVE_SIZE = (380, 640)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="mozhi", description="Mozhi voice translator")
    parser.add_argument(
        "--smoke",
        type=float,
        metavar="SECONDS",
        help="open the window, then close it after SECONDS (for automated checks)",
    )
    parser.add_argument("--debug", action="store_true", help="verbose logging, web dev tools")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    log_file = setup_logging(config.logs_dir(), level=logging.DEBUG if args.debug else logging.INFO)
    log.info("Mozhi %s starting; data in %s; log %s", __version__, config.app_dir(), log_file)

    from mozhi import env

    env.load_env()  # development: SARVAM_API_KEY from .env (registered with the redactor)

    try:  # a crash mid-call may have left Windows' default devices switched
        from mozhi.audio.com import com_initialized
        from mozhi.audio.defaults import restore_leftover

        with com_initialized():
            restore_leftover()
    except Exception as exc:  # noqa: BLE001
        log.warning("could not restore default devices: %s", exc)

    settings = config.load_settings()
    if not config.settings_path().exists():
        config.save_settings(settings)
        log.info("Wrote default settings")

    import webview  # imported late so config/logging work without a GUI

    from mozhi.ui.bridge import Api, EventPump

    pump = EventPump()
    windows: dict[str, object] = {}

    def open_live() -> None:
        live = webview.create_window(
            "Mozhi · live",
            url=str(WEB_DIR / "live.html"),
            js_api=api,
            width=LIVE_SIZE[0],
            height=LIVE_SIZE[1],
            min_size=(340, 480),
            on_top=True,
        )
        windows["live"] = live
        pump.attach("live", live)

        def on_closed() -> None:
            pump.detach("live")
            windows.pop("live", None)
            api.end_call()  # closing the window ends the call
            windows["main"].show()

        live.events.closed += on_closed
        windows["main"].hide()

    def close_live() -> None:
        live = windows.pop("live", None)
        pump.detach("live")
        if live is not None:
            try:
                live.destroy()
            except Exception:  # noqa: BLE001 - already closed by the host
                pass
        windows["main"].show()

    def save_dialog(filename: str) -> str | None:
        window = windows.get("main")
        if window is None:
            return None
        chosen = window.create_file_dialog(
            webview.SAVE_DIALOG,
            save_filename=filename,
            file_types=("Markdown (*.md)", "All files (*.*)"),
        )
        if not chosen:
            return None
        return chosen if isinstance(chosen, str) else chosen[0]

    api = Api(pump, open_live=open_live, close_live=close_live, save_dialog=save_dialog)
    main_window = webview.create_window(
        "Mozhi",
        url=str(WEB_DIR / "index.html"),
        js_api=api,
        width=MAIN_SIZE[0],
        height=MAIN_SIZE[1],
        min_size=(960, 640),
    )
    windows["main"] = main_window
    pump.attach("main", main_window)

    def on_main_closed() -> None:
        api.end_call()

    main_window.events.closed += on_main_closed

    def on_start() -> None:
        log.info("Window opened")
        if args.smoke:
            threading.Timer(args.smoke, main_window.destroy).start()

    webview.start(on_start, debug=args.debug)
    log.info("Mozhi closed")
    return 0
