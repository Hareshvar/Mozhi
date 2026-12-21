"""Windows default devices during a call (Architecture.md §3.1, §3.2).

Call apps left on "Default" follow Windows' default devices. If the default
output is the host's headphones, Meet plays the other person's real voice
there, under Mozhi's translation (seen in the first Phase 4 call). So for
the length of a call Mozhi makes:

    default output     -> the laptop speakers (muted; Mozhi listens there)
    default microphone -> CABLE Output (Mozhi's translated voice)

and puts the previous defaults back when the call ends. Mozhi itself opens
its devices by name, so it is not affected. The previous defaults are also
written to restore_defaults.json, so if Mozhi crashes mid-call they are put
back on the next start.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from mozhi import config
from mozhi.audio.devices import Flow, Role

log = logging.getLogger(__name__)

ROLES = (Role.CONSOLE, Role.MULTIMEDIA, Role.COMMUNICATIONS)
STATE_FILE = "restore_defaults.json"

Previous = list[tuple[str, int, str]]  # (flow, role, endpoint id)


def _state_path() -> Path:
    return config.app_dir() / STATE_FILE


def plan_switch(targets: dict[Flow, str | None], current) -> tuple[Previous, list[tuple]]:
    """What to change: (previous defaults to restore, [(endpoint id, role), ...] to set).

    `current(flow, role)` returns the endpoint id that is the default now.
    Roles already on the target are left alone.
    """
    previous: Previous = []
    changes: list[tuple] = []
    for flow, target in targets.items():
        if not target:
            continue
        for role in ROLES:
            now = current(flow, role)
            if now and now != target:
                previous.append((str(flow), int(role), now))
                changes.append((target, role))
    return previous, changes


def switch(speakers_id: str | None, cable_output_id: str | None) -> Previous:
    """Point Windows' defaults at the laptop speakers and CABLE Output. Returns what to restore."""
    from mozhi.audio.devices import get_default, set_default

    targets = {Flow.RENDER: speakers_id, Flow.CAPTURE: cable_output_id}
    previous, changes = plan_switch(targets, get_default)
    if not changes:
        return []
    _save(previous)  # first, so a crash mid-way can still be undone
    for endpoint_id, role in changes:
        try:
            set_default(endpoint_id, (role,))
        except Exception as exc:  # noqa: BLE001
            log.warning("could not set the default device (%s): %s", role.name, exc)
    log.info("default devices switched for the call (%d roles)", len(changes))
    return previous


def restore(previous: Previous) -> int:
    from mozhi.audio.devices import endpoint_active, set_default

    restored = 0
    for _flow, role, endpoint_id in previous:
        if not endpoint_active(endpoint_id):
            continue  # unplugged since: Windows has already picked another default
        try:
            set_default(endpoint_id, (Role(role),))
            restored += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("could not restore the default device: %s", exc)
    _clear()
    if previous:
        log.info("default devices restored (%d roles)", restored)
    return restored


def restore_leftover() -> int:
    """At start-up: undo a switch left behind by a crash."""
    path = _state_path()
    if not path.exists():
        return 0
    try:
        previous = [tuple(x) for x in json.loads(path.read_text(encoding="utf-8"))]
    except (OSError, ValueError):
        _clear()
        return 0
    log.info("restoring default devices left from an earlier call")
    return restore(previous)


def _save(previous: Previous) -> None:
    path = _state_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(previous), encoding="utf-8")
    os.replace(tmp, path)


def _clear() -> None:
    try:
        _state_path().unlink()
    except FileNotFoundError:
        pass
