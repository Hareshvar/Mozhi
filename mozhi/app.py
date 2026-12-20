"""Mozhi entry point: sets up config and logging, then opens the UI.

Phase 0: opens an empty main window to prove the pywebview stack works.
The engine is started here from Phase 2 on.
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

    settings = config.load_settings()
    if not config.settings_path().exists():
        config.save_settings(settings)
        log.info("Wrote default settings")

    import webview  # imported late so config/logging work without a GUI

    window = webview.create_window(
        "Mozhi",
        url=str(WEB_DIR / "index.html"),
        width=MAIN_SIZE[0],
        height=MAIN_SIZE[1],
        min_size=(960, 640),
    )

    def on_start() -> None:
        log.info("Window opened")
        if args.smoke:
            threading.Timer(args.smoke, window.destroy).start()

    webview.start(on_start, debug=args.debug)
    log.info("Mozhi closed")
    return 0
