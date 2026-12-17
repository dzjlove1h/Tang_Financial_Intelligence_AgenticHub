"""Dedicated member-only application. No local or bearer identity overrides."""

from fastapi import FastAPI

from app.http_errors import install_error_contract
from app.knowledge_access import router as anchor_router
from app.session_store import install_session_controls

from .community import router as community_router
from .engagement import router as engagement_router
from .groups import router as group_router
from .personal_bot import router as bot_router
from .reading import router as reading_router
from .reads import router as read_router
from .store import transaction
from .writes import router as write_router

app = FastAPI(title="Lingkuan · Member knowledge and community", version="1")
install_session_controls(app)
install_error_contract(app)
app.include_router(anchor_router)
app.include_router(reading_router)
app.include_router(bot_router)
app.include_router(group_router)
app.include_router(engagement_router)
app.include_router(read_router)
app.include_router(write_router)
app.include_router(community_router)


@app.get("/health")
def health() -> dict:
    """Check the restricted role and schema without returning any data."""
    with transaction(
        {
            "org_id": "00000000-0000-0000-0000-000000000000",
            "user_id": "00000000-0000-0000-0000-000000000000",
        }
    ) as db:
        db.execute(
            """SELECT notes.public_id FROM knowledge.highlights, knowledge.reading,
                      knowledge.bot_access, knowledge.notes LIMIT 0"""
        )
    from app.db import database

    with database() as db:
        db.execute(
            """SELECT comments.segments,comments.edited_at FROM community.posts, community.reactions,
                      community.notifications, community.reports, community.groups,
                      community.group_members, community.comments LIMIT 0"""
        )
    return {"status": "ready"}
