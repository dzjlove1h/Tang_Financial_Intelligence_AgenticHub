"""Local operator entry point; use via docker compose exec -T api."""

import argparse
import json
import sys
from decimal import Decimal
from uuid import UUID

from .db import database
from .providers import ManualInput, budget_status, configure_limits, import_manual, reconcile_charge


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("import", help="Stage one authorized JSON document from stdin")
    command.add_argument("--id", type=UUID, required=True, help="Stable import operation UUID")
    commands.add_parser("usage", help="Show provider and platform monthly budgets in UTC")
    limits = commands.add_parser(
        "limits", help="Set limits for an existing local provider or platform"
    )
    limits.add_argument("kind", choices=("provider", "platform"))
    limits.add_argument("name")
    limits.add_argument("--daily-calls", type=int, required=True)
    limits.add_argument("--monthly-budget", type=Decimal, required=True)
    daily = limits.add_mutually_exclusive_group()
    daily.add_argument(
        "--daily-budget", type=Decimal, help="UTC daily spending cap in the platform currency"
    )
    daily.add_argument(
        "--clear-daily-budget", action="store_true", help="Remove the separate daily spending cap"
    )
    limits.add_argument("--enabled", action=argparse.BooleanOptionalAction)
    statement = commands.add_parser(
        "reconcile-charge", help="Confirm one request charge from a provider statement"
    )
    statement.add_argument("--attempt-id", type=UUID, required=True)
    statement.add_argument("--amount", type=Decimal, required=True)
    statement.add_argument("--currency", required=True)
    statement.add_argument("--reference", required=True)
    args = parser.parse_args()
    with database() as cursor:
        if args.command == "import":
            item = ManualInput.model_validate_json(sys.stdin.read())
            result = {"id": str(args.id), "status": import_manual(cursor, item, args.id)}
        elif args.command == "reconcile-charge":
            try:
                result = reconcile_charge(
                    cursor, args.attempt_id, args.amount, args.currency, args.reference
                )
            except ValueError as error:
                parser.error(str(error))
        elif args.command == "limits":
            try:
                result = configure_limits(
                    cursor,
                    args.kind,
                    args.name,
                    args.daily_calls,
                    args.monthly_budget,
                    args.enabled,
                    daily_budget=args.daily_budget,
                    clear_daily_budget=args.clear_daily_budget,
                )
            except ValueError as error:
                parser.error(str(error))
        else:
            cursor.execute(
                """WITH usage AS (
                    SELECT p.id,p.platform,p.enabled,p.monthly_budget,p.daily_budget,
                           coalesce(sum(u.total_cost) FILTER (WHERE u.request_time >= date_trunc('day',now(),'UTC')),0) AS daily_spent,
                           count(u.attempt_id) AS calls,coalesce(sum(u.total_cost),0) AS spent,
                           coalesce(sum(u.total_cost) FILTER (WHERE u.is_billable IS NULL),0) AS reserved_cost,
                           coalesce(sum(u.total_cost) FILTER (WHERE u.is_billable IS NOT NULL),0) AS confirmed_cost
                      FROM data.providers p LEFT JOIN data.provider_usage_records u
                        ON u.provider_id=p.id AND u.request_time>=date_trunc('month',now(),'UTC')
                     GROUP BY p.id
                ) SELECT u.*,l.currency,l.monthly_budget AS platform_budget,l.daily_budget AS platform_daily_budget,
                         sum(u.daily_spent) OVER (PARTITION BY u.platform) AS platform_daily_spent,
                         sum(u.spent) OVER (PARTITION BY u.platform) AS platform_spent
                    FROM usage u JOIN data.platform_limits l USING(platform) ORDER BY u.id"""
            )
            result = [
                dict(
                    row,
                    status=budget_status(row["spent"], row["monthly_budget"]),
                    platform_status=budget_status(row["platform_spent"], row["platform_budget"]),
                )
                for row in cursor.fetchall()
            ]
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
