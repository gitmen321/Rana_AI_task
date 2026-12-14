"""Explicit hosted demo smoke check. Never targets a non-Supabase or unmarked project."""

import argparse
import os
from datetime import datetime, timezone
from uuid import UUID, uuid4, uuid5

from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import make_url

from app.fake_dialler import FakeDialler, FakeResult
from app.models import CallAttempt, Campaign, DoNotCall, IdempotencyKey, Lead, Workspace
from app.store import get_store
from app.worker import Worker


FIXED_TIME = datetime(2030, 1, 1, 4, 0, tzinfo=timezone.utc)  # 09:30 IST
MIGRATION_HEAD = "e62d91f3b08c"


def check_opt_in() -> None:
    if os.environ.get("HOSTED_DEMO_SMOKE_OPT_IN") != "YES_RUN_HOSTED_DEMO":
        raise SystemExit("Set HOSTED_DEMO_SMOKE_OPT_IN=YES_RUN_HOSTED_DEMO to opt in")
    project_ref = os.environ.get("HOSTED_DEMO_PROJECT_REF", "").strip().lower()
    if not project_ref or not project_ref.isalnum():
        raise SystemExit("Set HOSTED_DEMO_PROJECT_REF to the dedicated demo project ref")
    url = make_url(os.environ["DATABASE_URL"])
    host = (url.host or "").lower()
    user = (url.username or "").lower()
    direct = host == f"db.{project_ref}.supabase.co"
    session_pooler = host.endswith(".pooler.supabase.com") and user.endswith(f".{project_ref}")
    if not (direct or session_pooler) or url.port == 6543:
        raise SystemExit("DATABASE_URL must point to the named Supabase demo project via direct or session connection")


def identifiers(run_id: UUID) -> tuple[UUID, UUID, str, str]:
    return (
        uuid5(run_id, "campaign"),
        uuid5(run_id, "lead"),
        f"+999{run_id.int % 10**12:012d}",
        f"hosted-smoke:{run_id}",
    )


def check_schema(store) -> None:
    with store.sessions() as session:
        version = session.scalar(text("SELECT version_num FROM alembic_version"))
    if version != MIGRATION_HEAD:
        raise SystemExit("Demo database must be migrated to the worker Alembic head first")


def verify(store, run_id: UUID, campaign_id: UUID, lead_id: UUID) -> dict:
    with store.sessions() as session:
        workspace = session.get(Workspace, run_id)
        campaign = session.get(Campaign, campaign_id)
        lead = session.get(Lead, lead_id)
        attempts = session.scalars(
            select(CallAttempt).where(
                CallAttempt.workspace_id == run_id,
                CallAttempt.lead_id == lead_id,
            )
        ).all()
        held = session.scalar(
            select(func.count(CallAttempt.id)).where(
                CallAttempt.workspace_id == run_id,
                CallAttempt.status.in_(("reserved", "unknown")),
            )
        )
        if not (
            workspace and campaign and lead and campaign.workspace_id == run_id
            and lead.campaign_id == campaign_id and len(attempts) == 1
            and attempts[0].reserved_seconds == 60
            and attempts[0].charged_seconds == 45
            and attempts[0].status == "settled"
            and attempts[0].outcome == "success"
            and workspace.available_seconds == 15
            and workspace.call_cap == 1
            and campaign.status == "finished"
            and lead.status == "completed"
            and held == 0
        ):
            raise AssertionError("Hosted smoke result did not match expected accounting")
        return {
            "run_id": str(run_id),
            "campaign_id": str(campaign_id),
            "lead_id": str(lead_id),
            "attempt_id": str(attempts[0].id),
            "reserved_seconds": attempts[0].reserved_seconds,
            "charged_seconds": attempts[0].charged_seconds,
            "available_seconds": workspace.available_seconds,
            "held_slots": held,
        }


def run_smoke(store) -> None:
    run_id = uuid4()
    campaign_id, lead_id, phone, request_key = identifiers(run_id)
    print(f"smoke_run_id={run_id}")
    with store.sessions.begin() as session:
        session.add(Workspace(id=run_id, available_seconds=60, call_cap=1))
        session.flush()
        session.add(Campaign(id=campaign_id, workspace_id=run_id))
        session.flush()
        session.add(Lead(id=lead_id, campaign_id=campaign_id,
                         phone_normalized=phone, next_attempt_at=FIXED_TIME))
    outcome, _, _ = store.start_campaign(run_id, campaign_id, request_key)
    if outcome != "accepted":
        raise AssertionError("Fresh smoke campaign did not start")
    worker = Worker(
        store, FakeDialler([FakeResult("success", 45)]), lambda: FIXED_TIME,
        max_seconds=60, campaign_id=campaign_id,
    )
    if worker.run_once() != 1:
        raise AssertionError("Smoke worker did not process exactly one lead")
    result = verify(store, run_id, campaign_id, lead_id)
    if store.settle(UUID(result["attempt_id"]), "success", 45, FIXED_TIME):
        raise AssertionError("Duplicate settlement changed a settled attempt")
    print(result)
    print(f"""PostgreSQL verification SQL:
SELECT w.id AS run_id, c.id AS campaign_id, l.id AS lead_id,
       a.id AS attempt_id, a.status AS attempt_status,
       a.reserved_seconds, a.charged_seconds,
       w.available_seconds, w.call_cap,
       (SELECT count(*) FROM dialler.call_attempts h
        WHERE h.workspace_id = w.id AND h.status IN ('reserved', 'unknown')) AS held_slots,
       (SELECT count(*) FROM dialler.call_attempts x
        WHERE x.lead_id = l.id AND x.charged_seconds > 0) AS charged_attempts
FROM dialler.workspaces w
JOIN dialler.campaigns c ON c.workspace_id = w.id
JOIN dialler.leads l ON l.campaign_id = c.id
JOIN dialler.call_attempts a ON a.lead_id = l.id AND a.workspace_id = w.id
WHERE w.id = '{run_id}'::uuid
  AND c.id = '{campaign_id}'::uuid
  AND l.id = '{lead_id}'::uuid;""")
    print("Rows retained for PostgreSQL verification. Cleanup is a separate explicit command.")


def cleanup(store, run_id: UUID) -> None:
    campaign_id, lead_id, phone, request_key = identifiers(run_id)
    with store.sessions.begin() as session:
        workspace = session.get(Workspace, run_id)
        campaign = session.get(Campaign, campaign_id)
        lead = session.get(Lead, lead_id)
        if not (workspace and campaign and lead and campaign.workspace_id == run_id
                and lead.campaign_id == campaign_id and lead.phone_normalized == phone):
            raise SystemExit("No matching smoke-owned rows found; nothing deleted")
        campaigns = session.scalar(select(func.count(Campaign.id)).where(Campaign.workspace_id == run_id))
        leads = session.scalar(select(func.count(Lead.id)).where(Lead.campaign_id == campaign_id))
        keys = session.scalars(select(IdempotencyKey).where(IdempotencyKey.workspace_id == run_id)).all()
        blocked = session.scalar(select(func.count()).select_from(DoNotCall).where(DoNotCall.workspace_id == run_id))
        foreign_attempts = session.scalar(select(func.count(CallAttempt.id)).where(
            CallAttempt.workspace_id == run_id, CallAttempt.lead_id != lead_id
        ))
        if (campaigns != 1 or leads != 1 or blocked != 0 or foreign_attempts != 0
                or any(key.request_key != request_key for key in keys)):
            raise SystemExit("Smoke workspace contains unexpected rows; nothing deleted")
        session.execute(delete(CallAttempt).where(
            CallAttempt.workspace_id == run_id, CallAttempt.lead_id == lead_id
        ))
        session.execute(delete(IdempotencyKey).where(
            IdempotencyKey.workspace_id == run_id,
            IdempotencyKey.campaign_id == campaign_id,
            IdempotencyKey.request_key == request_key,
        ))
        session.execute(delete(Lead).where(Lead.id == lead_id, Lead.campaign_id == campaign_id))
        session.execute(delete(Campaign).where(Campaign.id == campaign_id, Campaign.workspace_id == run_id))
        session.execute(delete(Workspace).where(Workspace.id == run_id))
    print(f"deleted_smoke_run_id={run_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cleanup-run-id", type=UUID)
    args = parser.parse_args()
    check_opt_in()
    store = get_store()
    check_schema(store)
    if args.cleanup_run_id:
        cleanup(store, args.cleanup_run_id)
    else:
        run_smoke(store)


if __name__ == "__main__":
    main()
