"""Keep the running server on the code that is on disk.

Streamlit Community Cloud pulls a push into the live process instead of restarting it. Page scripts are read from
disk on every run, but modules they import (voice_engine, satya_ui, src.ai_interviewer, ...) stay in sys.modules.
Streamlit only evicts changed modules when a session's file watcher saw the change, so a push that landed while no
tab was open left a new page running against an old module: "module 'voice_engine' has no attribute
'SOURCE_LANGUAGES'" (2026-12-31).

ui/app.py calls `refresh()` at the top of every run, before it imports anything of the project's. When a project
module's file changed after it was loaded, every project module is dropped from sys.modules (as Streamlit's own
watcher does) and the run re-imports them fresh. Modules holding process state that must exist once (the embedded
Qdrant client and embedder, database engines, quota counters, the Redis and bucket clients, the index lock) are
kept; if one of those changed, it is logged once and takes effect at the next restart.
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, List

logger = logging.getLogger("satyasetu")

# Never dropped (see the module docstring). The bare "src" package stays too, so children imported again bind to
# the same parent package as the kept ones.
KEEP_PACKAGE = "src"
KEEP = ("src.config", "src.db", "src.quota_governor", "src.cache", "src.storage", "src.retrieval", "src.ingestion")


def kept(name: str) -> bool:
    return name == KEEP_PACKAGE or any(name == k or name.startswith(k + ".") for k in KEEP)


def project_modules(folders: Iterable[Path]) -> Dict[str, int]:
    """Loaded modules whose source file is inside one of `folders` (installed packages excluded): name -> mtime."""
    roots = [Path(f).resolve() for f in folders]
    found: Dict[str, int] = {}
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if not file or name in ("__main__", __name__):  # app.py reloads this module itself on every run
            continue
        try:
            path = Path(file).resolve()
            if "site-packages" in path.parts or not any(root in path.parents for root in roots):
                continue
            found[name] = path.stat().st_mtime_ns
        except (OSError, ValueError):
            continue
    return found


def refresh(registry: Dict[str, object], folders: Iterable[Path]) -> List[str]:
    """Drop stale project modules from sys.modules and return their names.

    `registry` lives as long as the server process (st.cache_resource in app.py) and holds the file times seen so
    far. A new registry while project modules are already loaded means app.py itself was just updated under a
    running server, so those modules may be old: they are dropped once.
    """
    stamps: Dict[str, int] = registry.setdefault("stamps", {})  # type: ignore[assignment]
    warned: set = registry.setdefault("warned", set())  # type: ignore[assignment]
    first = not registry.get("started")
    registry["started"] = True
    # A module seen for the first time was imported after the previous check started: if its file is newer than
    # that, it may have changed after the import (the gap between two checks), so it counts as changed too.
    since = int(registry.get("checked_at", 0))  # type: ignore[arg-type]
    registry["checked_at"] = time.time_ns()
    current = project_modules(folders)
    changed = list(current) if first else [
        n for n, t in current.items() if (stamps[n] != t if n in stamps else t > since)]

    for name in changed:
        if kept(name) and not first and name not in warned:
            warned.add(name)
            logger.warning("%s changed on disk; it holds process state, so it updates at the next restart.", name)
    dropped: List[str] = []
    if any(not kept(n) for n in changed):
        dropped = [n for n in current if not kept(n)]
        for name in dropped:
            sys.modules.pop(name, None)
        logger.warning("Code updated on disk: re-importing %d project modules.", len(dropped))

    for name, mtime in current.items():
        if name in dropped:
            stamps.pop(name, None)  # stamped again once the run has imported it
        else:
            stamps[name] = mtime
    return dropped
