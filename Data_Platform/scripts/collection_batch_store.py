"""Database side of the local batch consumer. No schedules, shell commands or HTTP listener."""

from uuid import UUID

from app.collector_queue import Completion, claim, complete
from app.db import database
from scripts.collector_transport import serve


def _poll(worker_id: str, capabilities: list[str], busy: list[str]) -> dict:
    with database() as cur:
        cur.execute(
            """INSERT INTO data.collector_batch_workers AS w(capability,worker_id)
               SELECT c,%s FROM unnest(%s::text[]) c ORDER BY c
               ON CONFLICT(capability) DO UPDATE SET worker_id=excluded.worker_id,seen_at=clock_timestamp()
               WHERE w.seen_at<clock_timestamp()-interval '5 seconds'""",
            (worker_id, capabilities),
        )
        # Discover work only. The ordinary queue performs the atomic lease and rechecks policy.
        cur.execute(
            """SELECT DISTINCT ON (b.platform) b.platform,b.collector_type,b.id AS batch_id,
                      array_agg(j.id::text ORDER BY j.ready_at,j.id) AS ids
               FROM data.collector_jobs j
               JOIN data.collector_batch_items i ON i.job_id=j.id
               JOIN data.collector_batches b ON b.id=i.batch_id
               JOIN data.collector_platform_settings p ON p.org_id=b.org_id AND p.platform=b.platform
               WHERE coalesce(b.collector_type,b.platform)=ANY(%s) AND NOT (b.platform=ANY(%s))
                 AND ((p.enabled AND j.status IN ('queued','retrying') AND j.ready_at<=now())
                      OR (j.status='running' AND j.lease_until<=now()))
               GROUP BY b.platform,b.id ORDER BY b.platform,min(j.ready_at),b.created_at,b.id""",
            (capabilities, busy),
        )
        return {"groups": cur.fetchall()}


def dispatch(req: dict) -> dict:
    """Handle a fixed worker operation. Invalid requests fail before starting collection."""
    op = req["op"]
    if op == "poll":
        return _poll(str(UUID(req["worker_id"])), req["capabilities"], req["busy"])
    if op == "disconnect":
        with database() as cur:
            cur.execute(
                "DELETE FROM data.collector_batch_workers WHERE worker_id=%s",
                (str(UUID(req["worker_id"])),),
            )
        return {}
    if op == "claim":
        if not req["ids"]:
            raise ValueError("empty_batch_scope")
        job = claim([req["platform"]], job_ids=req["ids"], supports_weixinmp_v2=True)
        return {"job": job}
    if op == "complete":
        saved = complete(Completion.model_validate(req["payload"]))
        return {"status": saved["status"] if saved else "replaced"}
    raise ValueError("unknown_command")


if __name__ == "__main__":
    serve(dispatch, namespace="batch")
