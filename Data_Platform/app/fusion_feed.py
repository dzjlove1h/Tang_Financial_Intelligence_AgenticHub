"""Read-only labels for explicitly scoped simulations. No evidence or job creation."""

from uuid import UUID

from fastapi import HTTPException

from . import fusion_jobs as jobs
from .analysis_config import AnalysisSettings
from .auth import Actor
from .fusion_inputs import material
from .fusion_store import revision


def add_preview_labels(db, actor: Actor, rows: list[dict]) -> None:
    """Attach minimal authorized indicators only. Never replace the legacy summary preview."""
    if not jobs.enabled():
        return
    scopes = AnalysisSettings.from_env()
    ids = {p.split("/")[1] for p in scopes.scope.split(",") if p.count("/") == 2}
    for row in rows:
        if str(row["id"]) not in ids:
            continue
        try:
            source = material(db, actor, UUID(str(row["id"])), row["version"])
            current = revision(db, source)
        except HTTPException:
            continue
        if current:
            gaps = current["coverage_detail"]["state"] != "complete"
            row["analysis_preview"] = {
                "origin": "simulation",
                "revision_id": current["revision_id"],
                "has_gaps": gaps,
                "coverage_label": "部分覆盖" if gaps else "已覆盖可用证据",
                "upgrade_available": current["upgrade_available"],
            }
