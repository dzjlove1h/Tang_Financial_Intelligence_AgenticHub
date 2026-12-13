"""Shared storage policy and local-run accounting for verified platform checkpoints."""

from uuid import NAMESPACE_URL, uuid5

from app.storage import audit


def enable_storage(cursor, source: dict, kinds: set[str], basis: str) -> None:
    """Initialize missing policies for this source using its existing member identity."""
    for kind in sorted(kinds):
        cursor.execute(
            """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,export_allowed,basis,changed_by)
               VALUES(%s,%s,true,false,%s,%s) ON CONFLICT DO NOTHING""",
            (source["id"], kind, basis, source["actor_id"]),
        )
        if cursor.rowcount:
            audit(cursor, source["id"], None, source["actor_id"], "policy_" + kind, basis)


def record_run(cursor, source: dict, inputs: list[str]) -> str:
    """Record completed intake and mark it consumed by the shared workflow."""
    operation = str(uuid5(NAMESPACE_URL, f"{source['platform']}-sync/" + "/".join(inputs)))
    cursor.execute(
        """INSERT INTO data.collection_runs(config_id,operation_id,mode,status,finished_at,
                                                discovered_count,detail_count,cursor_id)
           VALUES(%s,%s,'incremental','succeeded',clock_timestamp(),%s,%s,%s) RETURNING id""",
        (source["config_id"], operation, len(inputs), len(inputs), inputs[-1]),
    )
    run_id = cursor.fetchone()["id"]
    cursor.executemany(
        """INSERT INTO data.discovered_contents(config_id,input_id,first_run_id,state)
           VALUES(%s,%s,%s,'succeeded')""",
        [(source["config_id"], input_id, run_id) for input_id in inputs],
    )
    cursor.execute(
        """INSERT INTO data.source_sync_states(config_id,last_checked_at,last_success_at,last_new_content_at,last_cursor)
           VALUES(%s,now(),now(),now(),%s)
           ON CONFLICT(config_id) DO UPDATE SET last_checked_at=excluded.last_checked_at,
               last_success_at=excluded.last_success_at,last_new_content_at=excluded.last_new_content_at,
               last_cursor=excluded.last_cursor,consecutive_empty_runs=0
           WHERE source_sync_states.last_success_at IS NULL
              OR source_sync_states.last_success_at<=excluded.last_success_at""",
        (source["config_id"], inputs[-1]),
    )
    return run_id
