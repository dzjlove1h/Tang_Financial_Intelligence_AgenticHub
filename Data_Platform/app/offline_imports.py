"""Read authorized local pages through the same quota and idempotency checks."""

from uuid import UUID, uuid5

import psycopg2
from fastapi import APIRouter, HTTPException

from .auth import Actor, CurrentActor
from .db import database
from .import_adapters import (
    AccountMismatch,
    AuthorizedExport,
    ImportAdapter,
    ImportSource,
    NormalizedExport,
)
from .providers import import_manual
from .sources import visible_source

router = APIRouter(prefix="/v1/sources", tags=["offline imports"])


def import_page(source_id: UUID, request: ImportAdapter, actor: Actor) -> dict[str, int]:
    with database() as cursor:
        source = visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            "SELECT platform,handle,external_account_id FROM data.source_accounts WHERE id=%s",
            (source["account_id"],),
        )
        stats = {"staged": 0, "replayed": 0}
        try:
            page = request.resolve_account(ImportSource(source_id, **cursor.fetchone()))
            for native_id in page.list_ids():
                key = uuid5(request.operation_id, f"{source_id}/{native_id}")
                stats[import_manual(cursor, page.get_detail(native_id), key)] += 1
        except AccountMismatch as error:
            raise HTTPException(422, str(error)) from error
        except psycopg2.errors.CheckViolation as error:
            raise HTTPException(403, "Source retention policy forbids this input") from error
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
    return stats


@router.post("/{source_id}/imports/x-timeline")
def import_x_timeline(source_id: UUID, request: AuthorizedExport, actor: CurrentActor) -> dict:
    return import_page(source_id, request, actor)


@router.post("/{source_id}/imports/normalized")
def import_normalized(source_id: UUID, request: NormalizedExport, actor: CurrentActor) -> dict:
    return import_page(source_id, request, actor)


@router.get("/{source_id}/import-capabilities")
def import_capabilities(source_id: UUID, actor: CurrentActor) -> dict:
    """Report file formats and operator enablement for this source's local import provider."""
    with database() as cursor:
        source = visible_source(cursor, actor, source_id)
        cursor.execute(
            """SELECT a.platform, p.id AS provider_id, p.enabled FROM data.source_accounts a
                JOIN data.providers p ON p.id='manual-' || a.platform WHERE a.id=%s""",
            (source["account_id"],),
        )
        provider = cursor.fetchone()
    formats = ["normalized"]
    if provider["platform"] == "x":
        formats.append("x-timeline")
    return {**provider, "mode": "local_file", "formats": formats}
