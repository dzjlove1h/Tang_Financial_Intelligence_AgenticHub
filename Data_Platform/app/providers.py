"""Operator-side import and budget accounting for approved providers."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from psycopg2.extras import Json
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


class ManualInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    platform: Literal["xiaohongshu", "wechat", "x", "douyin"]
    source_ref: str = Field(min_length=1, max_length=500)
    source_url: HttpUrl | None = None
    title: str = Field(default="", max_length=1000)
    body_text: str = Field(default="", max_length=2_000_000)
    external_content_id: str | None = Field(default=None, min_length=1, max_length=500)
    published_at: datetime | None = None
    retention_basis: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def require_content(self):
        if not (self.source_url or self.body_text):
            raise ValueError("Provide an original link or authorized text")
        if self.published_at and self.published_at.tzinfo is None:
            raise ValueError("published_at must include a timezone")
        return self


class ProviderUnavailable(ValueError):
    """The provider is disabled or its operating budget is exhausted."""


def reserve(cursor, provider_id: str, endpoint: str, source_ref: str, attempt_id: UUID) -> None:
    """Reserve the declared maximum unit cost under both budget locks."""
    cursor.execute(
        """SELECT p.enabled, p.daily_calls, p.monthly_budget, p.daily_budget, p.platform,
                  l.daily_calls AS platform_calls, l.monthly_budget AS platform_budget,
                  l.daily_budget AS platform_daily_budget, l.currency, e.unit_cost
             FROM data.providers p JOIN data.platform_limits l USING (platform)
             JOIN data.provider_endpoints e ON e.provider_id=p.id
            WHERE p.id=%s AND e.endpoint=%s FOR UPDATE OF l,p""",
        (provider_id, endpoint),
    )
    policy = cursor.fetchone()
    if not policy or not policy["enabled"]:
        raise ProviderUnavailable("Provider or capability is unavailable")
    cursor.execute(
        """SELECT count(*) FILTER (WHERE u.request_time >= date_trunc('day', now(), 'UTC')) AS calls,
                  count(*) FILTER (WHERE u.provider_id=%s AND
                      u.request_time >= date_trunc('day', now(), 'UTC')) AS provider_calls,
                  coalesce(sum(total_cost) FILTER (WHERE u.request_time >= date_trunc('day', now(), 'UTC')),0) AS day_cost,
                  coalesce(sum(total_cost) FILTER (WHERE u.provider_id=%s AND
                       u.request_time >= date_trunc('day', now(), 'UTC')),0) AS provider_day_cost,
                  coalesce(sum(total_cost),0) AS cost,
                  coalesce(sum(total_cost) FILTER (WHERE u.provider_id=%s),0) AS provider_cost
             FROM data.provider_usage_records u JOIN data.providers p ON p.id=u.provider_id
            WHERE p.platform=%s AND u.request_time >= date_trunc('month',now(), 'UTC')""",
        (provider_id, provider_id, provider_id, policy["platform"]),
    )
    usage = cursor.fetchone()
    price = policy["unit_cost"]
    if (
        usage["calls"] >= policy["platform_calls"]
        or usage["provider_calls"] >= policy["daily_calls"]
    ):
        raise ProviderUnavailable("Daily call limit reached")
    if (
        policy["platform_daily_budget"] is not None
        and usage["day_cost"] + price > policy["platform_daily_budget"]
        or policy["daily_budget"] is not None
        and usage["provider_day_cost"] + price > policy["daily_budget"]
    ):
        raise ProviderUnavailable("Daily monetary budget exhausted")
    if (
        usage["cost"] + price > policy["platform_budget"]
        or usage["provider_cost"] + price > policy["monthly_budget"]
    ):
        raise ProviderUnavailable("Monthly budget exhausted")
    cursor.execute(
        """INSERT INTO data.provider_usage_records
           (attempt_id,provider_id,endpoint,source_ref,unit_cost,total_cost,currency)
           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (str(attempt_id), provider_id, endpoint, source_ref, price, price, policy["currency"]),
    )


def settle(
    cursor,
    attempt_id: UUID,
    status: str,
    billable: bool | None,
    elapsed_ms: int,
    request_id: str | None = None,
) -> None:
    """Record the transport outcome. Unknown billing retains its original reservation."""
    if not status.strip() or status == "reserved":
        raise ValueError("A completed transport outcome is required")
    cursor.execute(
        """UPDATE data.provider_usage_records SET response_status=%s,
                  is_billable=CASE WHEN reconciled_at IS NULL THEN %s ELSE is_billable END,
                  total_cost=CASE WHEN reconciled_at IS NOT NULL THEN total_cost
                                  WHEN %s IS FALSE THEN 0 ELSE unit_cost END,
                  latency_ms=%s, request_id=%s
            WHERE attempt_id=%s AND response_status='reserved'""",
        (status, billable, billable, elapsed_ms, request_id, str(attempt_id)),
    )
    if cursor.rowcount != 1:
        raise ValueError("Unknown or already settled attempt")


def reconcile_charge(
    cursor, attempt_id: UUID, amount: Decimal, currency: str, reference: str
) -> dict:
    """Apply a provider statement in the call's original currency, once per attempt."""
    currency = currency.strip().upper()
    reference = reference.strip()
    if (
        not amount.is_finite()
        or not 0 <= amount < 10_000_000_000
        or amount != amount.quantize(Decimal("0.000001"))
    ):
        raise ValueError("Supply a non-negative charge with at most six decimal places")
    if not 1 <= len(reference) <= 500:
        raise ValueError("Supply a statement reference of at most 500 characters")
    cursor.execute(
        """SELECT u.currency,u.total_cost,u.billing_reference,u.reconciled_at
             FROM data.provider_usage_records u JOIN data.providers p ON p.id=u.provider_id
             JOIN data.platform_limits l ON l.platform=p.platform
            WHERE u.attempt_id=%s FOR UPDATE OF l,p,u""",
        (str(attempt_id),),
    )
    row = cursor.fetchone()
    if not row or row["currency"] != currency:
        raise ValueError("Unknown attempt or currency mismatch")
    if row["reconciled_at"]:
        if row["total_cost"] != amount or row["billing_reference"] != reference:
            raise ValueError("Attempt already reconciled with a different charge or reference")
    else:
        cursor.execute(
            """UPDATE data.provider_usage_records SET total_cost=%s, is_billable=%s,
                      billing_reference=%s,reconciled_at=clock_timestamp() WHERE attempt_id=%s""",
            (amount, amount > 0, reference, str(attempt_id)),
        )
    return {
        "attempt_id": str(attempt_id),
        "amount": amount,
        "currency": currency,
        "replayed": bool(row["reconciled_at"]),
    }


def import_manual(cursor, item: ManualInput, attempt_id: UUID) -> str:
    """Stage an operator-authorized item exactly once; URLs remain references."""
    from time import monotonic

    started = monotonic()
    payload = item.model_dump(mode="json")
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(attempt_id),))
    cursor.execute("SELECT payload FROM data.manual_inputs WHERE id=%s", (str(attempt_id),))
    existing = cursor.fetchone()
    if existing:
        if existing["payload"] != payload:
            raise ValueError("Import identifier already belongs to different content")
        return "replayed"
    provider_id = f"manual-{item.platform}"
    reserve(cursor, provider_id, "manual_import", item.source_ref, attempt_id)
    cursor.execute(
        "INSERT INTO data.manual_inputs (id,payload) VALUES (%s,%s)",
        (str(attempt_id), Json(payload)),
    )
    settle(
        cursor, attempt_id, "success", False, int((monotonic() - started) * 1000), str(attempt_id)
    )
    cursor.execute("UPDATE data.providers SET health_checked_at=now() WHERE id=%s", (provider_id,))
    return "staged"


def configure_limits(
    cursor,
    kind: str,
    name: str,
    calls: int,
    budget: Decimal,
    enabled: bool | None,
    *,
    daily_budget: Decimal | None = None,
    clear_daily_budget: bool = False,
) -> dict:
    """Apply operating limits to an already registered capability inside one transaction."""
    if not 0 <= calls <= 2147483647:
        raise ValueError("Daily call limit must fit a non-negative integer")
    for amount in (budget, daily_budget):
        if amount is not None and (
            not amount.is_finite()
            or not 0 <= amount < 10_000_000_000
            or amount != amount.quantize(Decimal("0.000001"))
        ):
            raise ValueError("Budget must be non-negative with at most six decimal places")
    if clear_daily_budget and daily_budget is not None:
        raise ValueError("Choose a daily budget or clear it")
    update_day = clear_daily_budget or daily_budget is not None
    if kind == "platform" and enabled is None:
        cursor.execute(
            """UPDATE data.platform_limits SET daily_calls=%s, monthly_budget=%s,
                      daily_budget=CASE WHEN %s THEN %s ELSE daily_budget END WHERE platform=%s
                      RETURNING platform, daily_calls, monthly_budget, daily_budget, currency""",
            (calls, budget, update_day, daily_budget, name),
        )
    elif kind == "provider":
        cursor.execute(
            """UPDATE data.providers SET daily_calls=%s, monthly_budget=%s, enabled=coalesce(%s,enabled),
                      daily_budget=CASE WHEN %s THEN %s ELSE daily_budget END
                      WHERE id=%s RETURNING id, daily_calls, monthly_budget, daily_budget, enabled""",
            (calls, budget, enabled, update_day, daily_budget, name),
        )
    else:
        raise ValueError("Only a provider can be enabled or disabled")
    result = cursor.fetchone()
    if not result:
        raise ValueError("Unknown provider or platform")
    return dict(result)


def budget_status(spent: Decimal, budget: Decimal) -> str:
    if spent > 0 and spent >= budget:
        return "exhausted"
    if budget and spent >= budget * Decimal("0.8"):
        return "warning"
    return "within_limit"
