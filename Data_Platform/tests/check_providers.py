"""Pipe into python in the API container. All sample records roll back."""

from decimal import Decimal
from uuid import uuid4

from app.db import database
from app.providers import (
    ManualInput,
    ProviderUnavailable,
    budget_status,
    configure_limits,
    import_manual,
    reconcile_charge,
    reserve,
    settle,
)


class RollbackSample(Exception):
    pass


def expect_unavailable(cursor, provider):
    try:
        reserve(cursor, provider, "manual_import", "sample", uuid4())
    except ProviderUnavailable:
        return
    raise AssertionError("Expected a budget or capability rejection")


try:
    with database() as cursor:
        item = ManualInput(
            platform="x",
            source_ref="local-example",
            body_text="Original test",
            retention_basis="Operator-owned test text",
        )
        assert (
            configure_limits(cursor, "provider", "manual-x", 1000, Decimal("0"), False)["enabled"]
            is False
        )
        expect_unavailable(cursor, "manual-x")
        configure_limits(cursor, "provider", "manual-x", 1000, Decimal("0"), True)
        configure_limits(cursor, "platform", "x", 1000, Decimal("0"), None)
        attempt = uuid4()
        assert import_manual(cursor, item, attempt) == "staged"
        assert import_manual(cursor, item, attempt) == "replayed"
        try:
            import_manual(cursor, item.model_copy(update={"title": "changed"}), attempt)
        except ValueError:
            pass
        else:
            raise AssertionError("Conflicting replay succeeded")
        cursor.execute(
            "SELECT total_cost,is_billable FROM data.provider_usage_records WHERE attempt_id=%s",
            (str(attempt),),
        )
        row = cursor.fetchone()
        assert row["total_cost"] == 0 and row["is_billable"] is False
        expect_unavailable(cursor, "absent")
        cursor.execute(
            "UPDATE data.provider_endpoints SET unit_cost=1 WHERE provider_id='manual-x'"
        )
        expect_unavailable(cursor, "manual-x")
        cursor.execute("UPDATE data.platform_limits SET monthly_budget=10 WHERE platform='x'")
        expect_unavailable(cursor, "manual-x")
        cursor.execute("UPDATE data.providers SET monthly_budget=1 WHERE id='manual-x'")
        billable = uuid4()
        reserve(cursor, "manual-x", "manual_import", "sample", billable)
        settle(cursor, billable, "timeout", None, 4, "local-test")
        expect_unavailable(cursor, "manual-x")
        cursor.execute(
            "SELECT is_billable,total_cost,response_status FROM data.provider_usage_records WHERE attempt_id=%s",
            (str(billable),),
        )
        row = cursor.fetchone()
        assert (
            row["is_billable"] is None
            and row["total_cost"] == 1
            and row["response_status"] == "timeout"
        )
        reconcile_charge(cursor, billable, Decimal("0"), "CNY", "fixture-free")
        charged = uuid4()
        reserve(cursor, "manual-x", "manual_import", "sample", charged)
        settle(cursor, charged, "error", True, 5, "fixture-error")
        expect_unavailable(cursor, "manual-x")
        # A response may arrive after an invoice was imported for an interrupted request.
        configure_limits(cursor, "provider", "manual-x", 1000, Decimal("3"), True)
        late = uuid4()
        reserve(cursor, "manual-x", "manual_import", "sample", late)
        reconcile_charge(cursor, late, Decimal("0.4"), "CNY", "fixture-late")
        settle(cursor, late, "error", False, 9, "late-error")
        cursor.execute(
            "SELECT is_billable,total_cost,response_status FROM data.provider_usage_records WHERE attempt_id=%s",
            (str(late),),
        )
        late_row = cursor.fetchone()
        assert (
            late_row["is_billable"]
            and late_row["total_cost"] == Decimal("0.4")
            and late_row["response_status"] == "error"
        )
        cursor.execute(
            "UPDATE data.providers SET monthly_budget=10, daily_calls=0 WHERE id='manual-x'"
        )
        expect_unavailable(cursor, "manual-x")
        assert budget_status(Decimal("8"), Decimal("10")) == "warning"
        assert budget_status(Decimal("10"), Decimal("10")) == "exhausted"
        configure_limits(
            cursor, "provider", "manual-x", 1000, Decimal("100"), True, daily_budget=Decimal("0")
        )
        configure_limits(cursor, "platform", "x", 1000, Decimal("100"), None)
        expect_unavailable(cursor, "manual-x")
        preserved = configure_limits(cursor, "provider", "manual-x", 1001, Decimal("100"), True)
        assert preserved["daily_budget"] == 0
        configure_limits(
            cursor, "provider", "manual-x", 1000, Decimal("100"), True, clear_daily_budget=True
        )
        configure_limits(
            cursor, "platform", "x", 1000, Decimal("100"), None, daily_budget=Decimal("1")
        )
        expect_unavailable(cursor, "manual-x")
        cursor.execute("""UPDATE data.provider_usage_records SET request_time=date_trunc('day',now(),'UTC') - interval '1 second'
                          WHERE provider_id='manual-x'""")
        today = uuid4()
        reserve(cursor, "manual-x", "manual_import", "sample", today)
        expect_unavailable(cursor, "manual-x")
        settle(cursor, today, "denied", False, 1)
        reserve(cursor, "manual-x", "manual_import", "sample", uuid4())
        configure_limits(
            cursor, "platform", "x", 1000, Decimal("100"), None, clear_daily_budget=True
        )
        reserve(cursor, "manual-x", "manual_import", "sample", uuid4())
        raise RollbackSample
except RollbackSample:
    print(
        "PASS manual input, replay, unavailable provider, budget, quota, failure charge and warning"
    )
