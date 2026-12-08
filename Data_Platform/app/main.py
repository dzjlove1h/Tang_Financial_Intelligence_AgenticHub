import psycopg2
from fastapi import FastAPI, HTTPException

from .db import database
from .sources import router as sources_router

app = FastAPI(title="Tang Data Platform", version="0.1")
app.include_router(sources_router)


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
