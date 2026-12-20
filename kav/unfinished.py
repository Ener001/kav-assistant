"""Work that was still going when Kav closed (restart, update, crash, PC off): kept in data/unfinished.json and picked up
again at the next start.

Also kept here: what was asked without internet and needs it ("later").

Two kinds of work: research tasks (kav/tools/background.py) and agent missions (kav/agent.py). An entry is written when the work
starts, refreshed as it goes, and removed when it ends in any way other than Kav closing: finished, failed, or stopped by
the user. So whatever is still in the file at startup was cut off.
"""
from __future__ import annotations

import json
import logging
import threading
import time

from .config import ROOT_DIR

log = logging.getLogger(__name__)
FILE = ROOT_DIR / "data" / "unfinished.json"
MAX_TRIES = 3                          # something that takes Kav down each time isn't started for ever
MAX_AGE_H = 24                         # older than this: told, not started by itself
_lock = threading.Lock()
closing = False                        # Kav is shutting down: work that stops now isn't over


def _read() -> dict:
    try:
        got = json.loads(FILE.read_text("utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(items: dict):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def keep(key: str, kind: str, **data):
    """Remember this piece of work, or what's new about it."""
    with _lock:
        items = _read()
        old = items.get(key) or {"kind": kind, "tries": 1, "started": time.time()}
        items[key] = {**old, **data, "kind": kind}
        try:
            _write(items)
        except (OSError, TypeError, ValueError):
            log.warning("couldn't keep unfinished work", exc_info=True)


def over(key: str):
    """It ended. Does nothing while Kav is closing: then it's only cut off."""
    if closing:
        return
    with _lock:
        items = _read()
        if items.pop(key, None) is not None:
            try:
                _write(items)
            except OSError:
                log.warning("couldn't update unfinished work", exc_info=True)


def later(remove: bool = False) -> list[str]:
    """Requests kept until the internet is back (oldest first)."""
    with _lock:
        items = _read()
        mine = sorted((e.get("started", 0), k, e) for k, e in items.items() if isinstance(e, dict) and e.get("kind") == "later")
        if remove and mine:
            for _, k, _e in mine:
                items.pop(k)
            _write(items)
    return [str(e.get("task", "")) for _, _, e in mine]


def take() -> tuple[list[dict], list[dict]]:
    """At startup: (to go on with, only to mention). Empties the file; what goes on is written again by its new start."""
    with _lock:
        items = _read()
        if not items:
            return [], []
        try:
            _write({k: e for k, e in items.items() if isinstance(e, dict) and e.get("kind") == "later"})
        except OSError:
            log.warning("couldn't empty unfinished work", exc_info=True)
            return [], []                                    # otherwise the same work would start at every start
    go, tell = [], []
    for e in sorted((x for x in items.values() if isinstance(x, dict) and x.get("kind") != "later"), key=lambda x: x.get("started", 0)):
        fresh = time.time() - float(e.get("started") or 0) < MAX_AGE_H * 3600
        (go if fresh and int(e.get("tries", 1)) < MAX_TRIES else tell).append(e)
    return go, tell
