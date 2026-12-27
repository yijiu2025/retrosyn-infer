"""Compatibility patch: cap RetroChimera rule worker processes.

RetroChimera's RuleApplicationServer spawns `os.cpu_count()` processes by default.
Each one loads a full copy of the reaction rulebase, which on a 16-core machine
can submit tens of GB. We patch syntheseus' `cpu_count` before retrochimera is
imported. The cap comes from the Web setting `RULE_WORKERS` (rs:RULE_WORKERS),
passed to workers as RETROSIN_RULE_WORKERS by the gateway.
"""
from __future__ import annotations

import os


def resolve_rule_workers(default: int = 2) -> int:
    raw = os.environ.get("RETROSIN_RULE_WORKERS") or os.environ.get("RETRO_RULE_WORKERS") or ""
    try:
        value = int(raw) if str(raw).strip() else default
    except ValueError:
        value = default
    return max(1, min(16, value))


def apply_rule_worker_limit(workers: int | None = None) -> int:
    """Patch syntheseus' cpu_count (and retrochimera's imported copy) to return `workers`."""
    workers = max(1, min(16, int(workers if workers is not None else resolve_rule_workers())))
    patched = False
    targets = []
    try:
        from syntheseus.reaction_prediction.utils import misc as _misc
        targets.append(_misc)
    except Exception:  # pragma: no cover - dependency missing
        pass
    try:
        import syntheseus.reaction_prediction.utils as _u
        targets.append(_u)
    except Exception:  # pragma: no cover
        pass
    for mod in targets:
        if hasattr(mod, "cpu_count"):
            try:
                mod.cpu_count = lambda default=8, _w=workers: _w  # type: ignore[assignment]
                patched = True
            except Exception:  # pragma: no cover
                pass
    if patched:
        os.environ["RETRO_RULE_WORKERS"] = str(workers)
    return workers
