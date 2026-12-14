"""D3 simulated ledger. All rates are fictitious test values, not provider prices."""

import os
from decimal import Decimal

from fastapi import HTTPException
from psycopg2.extras import Json, execute_values

from .fusion_engine import CALL_LIMIT
from .fusion_inputs import Material, chunks

TARIFF = "synthetic-byte-v1"
OUTPUT_LIMIT = 256000
INPUT = Decimal("0.000001")
CACHED = Decimal("0.0000001")
OUTPUT = Decimal("0.000002")
HOLD = CALL_LIMIT * INPUT + OUTPUT_LIMIT * OUTPUT


def limits() -> tuple[Decimal, Decimal, Decimal]:
    """Read non-billable scenario caps. Fail closed on non-finite or negative values."""
    try:
        values = tuple(
            Decimal(os.getenv("DP_MM_SIM_" + k, "1000")) for k in ("ORG", "SOURCE", "ARTICLE")
        )
        if all(v.is_finite() and 0 <= v <= 1000000 for v in values):
            return values
    except ArithmeticError:
        pass
    raise HTTPException(503, "invalid_simulation_budget")


def quote(source: Material) -> dict:
    """Bound each extract and final synthesis, keeping the real cloud ceiling at zero."""
    calls = len(chunks(source.units))
    count = calls + 1 if calls else 0
    return {
        "calls_estimate": count,
        "cost_ceiling_cny": "0.00",
        "external_calls": 0,
        "simulation_ceiling_cny": str(HOLD * count),
        "price_version": TARIFF,
        "route": [
            {
                "stage": s,
                "provider": "simulation",
                "input_kinds": ["text", "evidence_ids"],
                "max_calls": v,
                "external": False,
            }
            for s, v in [("extract", calls), ("synthesize", int(bool(calls)))]
        ],
    }


def reserve(db, job: dict, stages: dict[int, str]) -> None:
    """Reserve only missing calls, serializing per organization. Raise 429 before dispatch."""
    if not stages:
        return
    org = job["org_id"]
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,731041))", (org,))
    db.execute(
        """WITH amounts AS (
         SELECT source_id,content_id,coalesce(actual_cny,reserved_cny) AS cost
         FROM data.analysis_usage WHERE org_id=%s AND state<>'released'
         AND (state IN ('reserved','sent','unknown_charge') OR
              started_at>=date_trunc('day',now(),'Asia/Shanghai')))
         SELECT coalesce(sum(cost),0) AS org,
            coalesce(sum(cost) FILTER(WHERE source_id=%s),0) AS source,
            coalesce(sum(cost) FILTER(WHERE content_id=%s),0) AS article FROM amounts""",
        (org, job["source_id"], job["content_id"]),
    )
    totals = db.fetchone()
    for name, cap in zip(("org", "source", "article"), limits(), strict=True):
        if totals[name] + HOLD * len(stages) > cap:
            raise HTTPException(429, "simulation_budget_" + name)
    execute_values(
        db,
        """INSERT INTO data.analysis_usage(task_id,org_id,source_id,content_id,version,
        attempt_no,call_no,stage,provider,price_version,reserved_cny,state) VALUES %s""",
        [
            (
                job["id"],
                org,
                job["source_id"],
                job["content_id"],
                job["version"],
                job["attempts"],
                number,
                stage,
                "simulation",
                TARIFF,
                HOLD,
                "reserved",
            )
            for number, stage in stages.items()
        ],
    )


def dispatch(db, job: dict, number: int) -> str:
    """Mark exactly one unspent reservation as sent. Stale attempts are rejected."""
    db.execute(
        """UPDATE data.analysis_usage SET state='sent' WHERE task_id=%s AND attempt_no=%s
        AND call_no=%s AND state='reserved' RETURNING id""",
        (job["id"], job["attempts"], number),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(409, "reservation_unavailable")
    return str(row["id"])


def settle(
    db,
    uid: str,
    request_id: str,
    input_units: int,
    output_units: int,
    latency: int,
    cached: int = 0,
    thinking: int = 0,
) -> None:
    """Settle validated fixture usage exactly once, including operator reconciliation of unknowns."""
    if not (
        0 <= cached <= input_units <= CALL_LIMIT
        and 0 <= thinking <= output_units <= OUTPUT_LIMIT
        and 0 < len(request_id) <= 128
        and latency >= 0
    ):
        raise ValueError("invalid_usage")
    units = {
        "input": input_units,
        "cached_input": cached,
        "output": output_units,
        "thinking_in_output": thinking,
    }
    actual = INPUT * (input_units - cached) + CACHED * cached + OUTPUT * output_units
    db.execute(
        """UPDATE data.analysis_usage SET state='settled',units=%s,provider_request_id=%s,
        actual_cny=%s,latency_ms=%s,finished_at=now(),error_code=NULL
        WHERE id=%s AND state IN ('sent','unknown_charge')""",
        (Json(units), request_id, actual, latency, uid),
    )
    if not db.rowcount:
        db.execute(
            "SELECT provider_request_id,units FROM data.analysis_usage WHERE id=%s AND state='settled'",
            (uid,),
        )
        row = db.fetchone()
        if not row or row["provider_request_id"] != request_id or row["units"] != units:
            raise HTTPException(409, "usage_already_closed")


def release(db, tid: str, reason: str, *, rejected: bool = False) -> bool:
    """Free unsent units, preserve uncertain sent charges until reconciled. Return uncertainty."""
    db.execute(
        """UPDATE data.analysis_usage SET state=CASE WHEN state='sent' AND NOT %s THEN 'unknown_charge'
        ELSE 'released' END,error_code=%s,finished_at=now()
        WHERE task_id=%s AND state IN ('sent','reserved')""",
        (rejected, reason, tid),
    )
    db.execute(
        "SELECT 1 FROM data.analysis_usage WHERE task_id=%s AND state='unknown_charge'", (tid,)
    )
    return bool(db.fetchone())


def receipt(db, tid: str) -> dict:
    """Separate simulation totals, open reservations and confirmed zero external spend."""
    db.execute(
        """SELECT state,count(*) AS n,sum(coalesce(actual_cny,reserved_cny)) AS amount
        FROM data.analysis_usage WHERE task_id=%s GROUP BY state""",
        (tid,),
    )
    rows = {r["state"]: r for r in db.fetchall()}
    return {
        "origin": "simulation",
        "external_cost_cny": "0.00",
        "price_version": TARIFF,
        "counts": {k: v["n"] for k, v in rows.items()},
        "simulation_settled_cny": str(rows.get("settled", {}).get("amount", 0)),
        "simulation_held_cny": str(
            sum(r["amount"] for k, r in rows.items() if k in ("sent", "reserved", "unknown_charge"))
        ),
    }
