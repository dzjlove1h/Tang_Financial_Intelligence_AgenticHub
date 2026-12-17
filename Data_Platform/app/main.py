from pathlib import Path

import psycopg2
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from .accounts import router as accounts_router
from .agent_tools import router as agent_tools_router
from .ai_gateway import router as ai_router
from .ai_media import router as ai_media_router
from .anchors import router as anchors_router
from .article_detail import router as article_detail_router
from .collection_batches import router as batches_router
from .collectors import router as collectors_router
from .contents import router as contents_router
from .db import database, database_lifespan
from .deepseek import router as deepseek_router
from .enrichment import router as enrichment_router
from .events import router as events_router
from .flash.api import router as flash_router
from .flash.management import router as flash_management_router
from .follows import router as follows_router
from .fusion_voice import router as preview_voice_router
from .http_errors import install_error_contract
from .ingestion import router as ingestion_router
from .local_access import install_local_access
from .login import router as login_router
from .media import router as media_router
from .monitoring import router as monitoring_router
from .offline_imports import router as offline_imports_router
from .references import router as references_router
from .run_history import router as history_router
from .scheduling import router as scheduling_router
from .session_store import install_session_controls
from .source_imports import router as imports_router
from .sources import router as sources_router
from .speech import model_router as speech_model_router
from .speech import router as speech_router
from .storage import router as storage_router
from .wechat_verification import router as wechat_verification_router

app = FastAPI(title="Tang Data Platform", version="0.1", lifespan=database_lifespan)
install_session_controls(app)
install_error_contract(app)
install_local_access(app)
app.include_router(login_router)
app.include_router(accounts_router)
app.include_router(sources_router)
app.include_router(follows_router)
app.include_router(imports_router)
app.include_router(ingestion_router)
app.include_router(contents_router)
app.include_router(wechat_verification_router)
app.include_router(article_detail_router)
app.include_router(scheduling_router)
app.include_router(collectors_router)
app.include_router(batches_router)
app.include_router(flash_management_router)
app.include_router(flash_router)
app.include_router(history_router)
app.include_router(monitoring_router)
app.include_router(storage_router)
app.include_router(enrichment_router)
app.include_router(ai_router)
app.include_router(ai_media_router)
app.include_router(deepseek_router)
app.include_router(offline_imports_router)
app.include_router(media_router)
app.include_router(agent_tools_router)
app.include_router(references_router)
app.include_router(speech_router)
app.include_router(preview_voice_router)
app.include_router(speech_model_router)
app.include_router(events_router)
app.include_router(anchors_router)


@app.get("/health")
def health() -> dict[str, str]:
    """Return readiness only when the service role can reach its schema."""
    try:
        with database() as cursor:
            cursor.execute("SELECT has_schema_privilege(current_user, 'data', 'USAGE') AS ready")
            if not cursor.fetchone()["ready"]:
                raise HTTPException(503, "Database role is not ready")
    except psycopg2.Error as error:
        raise HTTPException(503, "Database unavailable") from error
    return {"status": "ready"}


app.mount("/ui", StaticFiles(directory=Path(__file__).parent / "web", html=True), name="ui")
