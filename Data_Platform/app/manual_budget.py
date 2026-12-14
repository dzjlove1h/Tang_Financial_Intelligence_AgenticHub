"""G6. Explicit manual reservations and settlements on the existing provider usage ledger."""

import os
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from uuid import uuid4

from fastapi import HTTPException

from .ai_media import Usage
from .ai_providers import DEFAULT_MODEL, GLM_ALIAS
from .analysis_manifest import Manifest, digest

PRICE_VERSION = "listed-cny-max-2026-12-14"
RATES = {DEFAULT_MODEL: ("2", "0.04", "8"), GLM_ALIAS: ("0.8", "0.23", "2.8")}
# Conservative estimates, not invoices. Hold at the high time-of-day tariff.
HOLDS = {"image": "0.170000", "video": "0.220000", "extract": "0.160000", "summary": "0.300000"}
UNIT = Decimal("0.000001")
PLATFORM = "manual_ai"


def policy() -> dict:
    """Fail closed on inactive, negative, non-finite or oversized spending controls."""
    try:
        limits = {
            "article": Decimal(os.getenv("DP_MM_ARTICLE_CNY", "0")),
            "daily": Decimal(os.getenv("DP_MM_DAILY_CNY", "0")),
        }
        calls = int(os.getenv("DP_MM_MAX_CALLS", "4"))
        if (
            not all(v.is_finite() and 0 <= v <= 10000 for v in limits.values())
            or not 0 <= calls <= 40
        ):
            raise ValueError
    except (ValueError, InvalidOperation):
        raise HTTPException(503, "invalid_budget") from None
    return {**limits, "calls": calls, "version": PRICE_VERSION}


def price(model: str, usage: Usage) -> Decimal:
    """Return a rounded-up, high-tariff usage estimate. Provider invoices remain authoritative."""
    regular, cached, out = map(Decimal, RATES[model])
    hit = (
        usage.prompt_cache_hit_tokens if usage.prompt_cache_hit_tokens <= usage.prompt_tokens else 0
    )
    amount = (usage.prompt_tokens - hit) * regular + hit * cached + usage.completion_tokens * out
    return (amount * UNIT).quantize(UNIT, rounding=ROUND_CEILING)


def _tag(m: Manifest) -> str:
    return digest([m.source_id, m.content_id])[:32]


def check(db, m: Manifest, amount: Decimal, *, lock: bool = False) -> None:
    """Serialize all deployments sharing this ledger. Day boundaries are in Shanghai."""
    if lock:
        db.execute("SELECT pg_advisory_xact_lock(731020,610)")
    limits = policy()
    db.execute(
        """SELECT coalesce(sum(total_cost) FILTER (WHERE request_time>=d.since),0) AS daily,
        coalesce(sum(total_cost) FILTER (WHERE request_time>=d.since AND left(request_id,32)=%s),0) AS article,
        count(*) FILTER (WHERE left(request_id,32)=%s AND is_billable IS NULL) AS pending
        FROM data.provider_usage_records CROSS JOIN
        (SELECT date_trunc('day',now(),'Asia/Shanghai') AS since) d
        WHERE provider_id IN ('manual-ai-deepseek','manual-ai-glm')
        AND (request_time>=d.since OR is_billable IS NULL)""",
        (_tag(m), _tag(m)),
    )
    usage = db.fetchone()
    if usage["pending"]:
        raise HTTPException(409, "settlement_pending")
    if amount <= 0 or any(usage[k] + amount > limits[k] for k in ("daily", "article")):
        raise HTTPException(402, "manual_budget_exceeded")


def reserve(db, m: Manifest, job: str, purpose: str, model: str) -> str:
    """Record a hold before the wire call. A detached or revoked task cannot erase it."""
    hold = Decimal(HOLDS[purpose])
    check(db, m, hold, lock=True)
    provider = "manual-ai-glm" if model == GLM_ALIAS else "manual-ai-deepseek"
    # Ledger labels only. Collection adapters must never be able to run these endpoints.
    db.execute(
        """INSERT INTO data.platform_limits(platform,daily_calls,monthly_budget)
        VALUES (%s,0,0) ON CONFLICT DO NOTHING""",
        (PLATFORM,),
    )
    db.execute(
        """INSERT INTO data.providers(id,platform,adapter,enabled,daily_calls,monthly_budget)
        VALUES (%s,%s,'manual_ai',false,0,0) ON CONFLICT DO NOTHING""",
        (provider, PLATFORM),
    )
    db.execute(
        """INSERT INTO data.provider_endpoints(provider_id,endpoint,category,unit_cost)
        VALUES (%s,%s,%s,0) ON CONFLICT DO NOTHING""",
        (provider, purpose, "media" if purpose in ("image", "video") else "detail"),
    )
    attempt = str(uuid4())
    db.execute(
        """INSERT INTO data.provider_usage_records(attempt_id,provider_id,endpoint,source_ref,
             request_id,unit_cost,total_cost,currency) VALUES (%s,%s,%s,%s,%s,%s,%s,'CNY')""",
        (attempt, provider, purpose, m.source_id, f"{_tag(m)}.{job}", hold, hold),
    )
    return attempt


def settle(db, attempt: str, status: str, latency: int, cost: Decimal | None) -> None:
    """Settle once, preserving unidentified charges and subsequent statement corrections."""
    db.execute(
        """UPDATE data.provider_usage_records SET response_status=%s,latency_ms=%s,
        is_billable=CASE WHEN reconciled_at IS NOT NULL THEN is_billable ELSE %s END,
        total_cost=CASE WHEN reconciled_at IS NOT NULL THEN total_cost ELSE coalesce(%s,total_cost) END
        WHERE attempt_id=%s AND response_status='reserved' AND provider_id IN ('manual-ai-deepseek','manual-ai-glm')""",
        (status, latency, cost > 0 if cost is not None else None, cost, attempt),
    )
    if db.rowcount != 1:
        raise HTTPException(409, "settlement_changed")


def usage(db, m: Manifest, job: str) -> dict:
    """A non-billable rejection and a genuinely unknown charge have distinct public states."""
    db.execute(
        """SELECT count(*) AS calls,coalesce(sum(total_cost) FILTER(WHERE is_billable),0) AS amount,
        coalesce(sum(total_cost) FILTER(WHERE is_billable IS NULL),0) AS pending,
        coalesce(sum(latency_ms),0) AS latency_ms FROM data.provider_usage_records
        WHERE provider_id IN ('manual-ai-deepseek','manual-ai-glm') AND request_id=%s""",
        (f"{_tag(m)}.{job}",),
    )
    row = db.fetchone()
    return {
        "calls": row["calls"],
        "estimated_cny": str(row["amount"]),
        "pending_cny": str(row["pending"]),
        "latency_ms": int(row["latency_ms"]),
        "tariff": PRICE_VERSION,
    }
