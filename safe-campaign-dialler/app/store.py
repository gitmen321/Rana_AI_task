import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from uuid import UUID

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import sessionmaker

from app.calling import calling_open, next_open
from app.models import CallAttempt, Campaign, DoNotCall, IdempotencyKey, Lead, Workspace


@dataclass(frozen=True)
class Reservation:
    attempt_id: UUID
    workspace_id: UUID
    lead_id: UUID
    phone: str
    max_seconds: int


class PostgresStore:
    def __init__(self, engine: Engine):
        self.sessions = sessionmaker(bind=engine)

    def create_campaign(self, workspace_id: UUID, phones: list[str]) -> UUID:
        with self.sessions.begin() as session:
            campaign = Campaign(workspace_id=workspace_id)
            session.add(campaign)
            session.flush()
            campaign_id = campaign.id

            session.add_all(
                [Lead(campaign_id=campaign_id, phone_normalized=p) for p in phones]
            )

        return campaign_id

    def get_campaign(self, workspace_id: UUID, campaign_id: UUID) -> dict | None:
        with self.sessions() as session:
            rows = session.execute(
                select(Campaign.status, Lead.status, func.count(Lead.id))
                .outerjoin(Lead, Lead.campaign_id == Campaign.id)
                .where(Campaign.id == campaign_id, Campaign.workspace_id == workspace_id)
                .group_by(Campaign.id, Lead.status)
            ).all()

        if not rows:
            return None

        counts = {lead_status: count for _, lead_status, count in rows if lead_status is not None}
        return {
            "campaign_id": str(campaign_id),
            "status": rows[0][0],
            "total_leads": sum(counts.values()),
            "lead_counts": counts,
        }

    def start_campaign(
        self, workspace_id: UUID, campaign_id: UUID, request_key: str
    ) -> tuple[str, int | None, dict | None]:
        with self.sessions.begin() as session:
            workspace = session.scalar(
                select(Workspace)
                .where(Workspace.id == workspace_id)
                .with_for_update()
            )
            if workspace is None:
                return "not_found", None, None

            campaign = session.scalar(
                select(Campaign).where(
                    Campaign.id == campaign_id,
                    Campaign.workspace_id == workspace_id,
                )
            )
            if campaign is None:
                return "not_found", None, None

            saved = session.scalar(
                select(IdempotencyKey).where(
                    IdempotencyKey.workspace_id == workspace_id,
                    IdempotencyKey.request_key == request_key,
                )
            )
            if saved is not None:
                if saved.campaign_id != campaign_id:
                    return "conflict", None, None
                return "replay", saved.response_status, saved.response_body

            if campaign.status == "draft":
                campaign.status = "started"

            response_body = {"campaign_id": str(campaign_id), "status": "started"}
            session.add(
                IdempotencyKey(
                    workspace_id=workspace_id,
                    request_key=request_key,
                    campaign_id=campaign_id,
                    response_status=202,
                    response_body=response_body,
                )
            )
            return "accepted", 202, response_body

    def due_lead_ids(
        self, now: datetime, limit: int = 16, campaign_id: UUID | None = None
    ) -> list[UUID]:
        with self.sessions() as session:
            query = (
                select(Lead.id)
                .join(Campaign, Campaign.id == Lead.campaign_id)
                .where(
                    Campaign.status == "started",
                    Lead.status.in_(("queued", "waiting_slot", "waiting_credit")),
                    Lead.next_attempt_at <= now,
                )
                .order_by(Lead.next_attempt_at, Lead.id)
                .limit(limit)
            )
            if campaign_id is not None:
                query = query.where(Campaign.id == campaign_id)
            return list(session.scalars(query))

    def _finish_if_done(self, session, campaign_id: UUID) -> None:
        remaining = session.scalar(
            select(func.count(Lead.id)).where(
                Lead.campaign_id == campaign_id,
                Lead.status.in_(("queued", "waiting_slot", "waiting_credit", "reserved", "unresolved")),
            )
        )
        if remaining == 0:
            session.get(Campaign, campaign_id).status = "finished"

    def reserve(self, lead_id: UUID, now: datetime, max_seconds: int) -> Reservation | None:
        if max_seconds <= 0:
            raise ValueError("max_seconds must be positive")
        if not calling_open(now):
            return None
        with self.sessions.begin() as session:
            workspace_id = session.scalar(
                select(Campaign.workspace_id)
                .join(Lead, Lead.campaign_id == Campaign.id)
                .where(Lead.id == lead_id)
            )
            if workspace_id is None:
                return None
            workspace = session.scalar(
                select(Workspace).where(Workspace.id == workspace_id).with_for_update()
            )
            if workspace is None:
                return None
            lead = session.scalar(
                select(Lead)
                .join(Campaign, Campaign.id == Lead.campaign_id)
                .where(
                    Lead.id == lead_id,
                    Campaign.workspace_id == workspace_id,
                    Campaign.status == "started",
                    Lead.status.in_(("queued", "waiting_slot", "waiting_credit")),
                    Lead.next_attempt_at <= now,
                )
            )
            if lead is None:
                return None
            blocked = session.scalar(
                select(DoNotCall.workspace_id).where(
                    DoNotCall.workspace_id == workspace_id,
                    DoNotCall.phone_normalized == lead.phone_normalized,
                )
            )
            if blocked is not None:
                lead.status = "skipped"
                session.flush()
                self._finish_if_done(session, lead.campaign_id)
                return None
            held = session.scalar(
                select(func.count(CallAttempt.id)).where(
                    CallAttempt.workspace_id == workspace_id,
                    CallAttempt.status.in_(("reserved", "unknown")),
                )
            )
            if held >= workspace.call_cap:
                lead.status = "waiting_slot"
                lead.next_attempt_at = now + timedelta(seconds=5)
                return None
            if workspace.available_seconds < max_seconds:
                lead.status = "waiting_credit"
                lead.next_attempt_at = now + timedelta(seconds=60)
                return None
            attempt_number = session.scalar(
                select(func.count(CallAttempt.id)).where(CallAttempt.lead_id == lead_id)
            ) + 1
            if attempt_number > 3:
                lead.status = "failed"
                session.flush()
                self._finish_if_done(session, lead.campaign_id)
                return None
            workspace.available_seconds -= max_seconds
            lead.status = "reserved"
            attempt = CallAttempt(
                workspace_id=workspace_id,
                lead_id=lead_id,
                attempt_number=attempt_number,
                status="reserved",
                reserved_seconds=max_seconds,
            )
            session.add(attempt)
            session.flush()
            return Reservation(attempt.id, workspace_id, lead_id, lead.phone_normalized, max_seconds)

    def dispatch_gate(self, attempt_id: UUID, now: datetime) -> str:
        with self.sessions.begin() as session:
            workspace_id = session.scalar(
                select(CallAttempt.workspace_id).where(CallAttempt.id == attempt_id)
            )
            if workspace_id is None:
                return "missing"
            workspace = session.scalar(
                select(Workspace).where(Workspace.id == workspace_id).with_for_update()
            )
            attempt = session.get(CallAttempt, attempt_id)
            if attempt.status != "reserved":
                return "already_handled"
            lead = session.get(Lead, attempt.lead_id)
            blocked = session.scalar(
                select(DoNotCall.workspace_id).where(
                    DoNotCall.workspace_id == workspace_id,
                    DoNotCall.phone_normalized == lead.phone_normalized,
                )
            )
            if blocked is None and calling_open(now):
                return "ready"
            workspace.available_seconds += attempt.reserved_seconds
            attempt.status = "cancelled"
            attempt.outcome = "do_not_call" if blocked is not None else "outside_hours"
            if blocked is not None:
                lead.status = "skipped"
            else:
                lead.status = "queued"
                lead.next_attempt_at = next_open(now)
            session.flush()
            self._finish_if_done(session, lead.campaign_id)
            return attempt.outcome

    def settle(self, attempt_id: UUID, outcome: str, charged_seconds: int, now: datetime) -> bool:
        if outcome not in {"success", "temporary_failure", "no_answer", "unknown"}:
            raise ValueError("Unknown fake dialler outcome")
        with self.sessions.begin() as session:
            workspace_id = session.scalar(
                select(CallAttempt.workspace_id).where(CallAttempt.id == attempt_id)
            )
            if workspace_id is None:
                return False
            workspace = session.scalar(
                select(Workspace).where(Workspace.id == workspace_id).with_for_update()
            )
            attempt = session.get(CallAttempt, attempt_id)
            if attempt.status not in {"reserved", "unknown"}:
                return False
            if outcome == "unknown":
                attempt.status = "unknown"
                session.get(Lead, attempt.lead_id).status = "unresolved"
                return True
            if charged_seconds < 0 or charged_seconds > attempt.reserved_seconds:
                raise ValueError("Simulated duration exceeds reservation")
            if outcome != "success" and charged_seconds != 0:
                raise ValueError("Unconnected call cannot be charged")
            lead = session.get(Lead, attempt.lead_id)
            workspace.available_seconds += attempt.reserved_seconds - charged_seconds
            attempt.charged_seconds = charged_seconds
            attempt.outcome = outcome
            attempt.status = "settled"
            if outcome == "success":
                lead.status = "completed"
            elif outcome == "temporary_failure" and attempt.attempt_number < 3:
                lead.status = "queued"
                lead.next_attempt_at = now + timedelta(seconds=30 * 2 ** (attempt.attempt_number - 1))
            else:
                lead.status = "failed"
            session.flush()
            self._finish_if_done(session, lead.campaign_id)
            return True

    def unresolved_attempt_ids(self, limit: int = 16) -> list[UUID]:
        with self.sessions() as session:
            return list(session.scalars(
                select(CallAttempt.id)
                .where(CallAttempt.status.in_(("reserved", "unknown")))
                .order_by(CallAttempt.id)
                .limit(limit)
            ))


@lru_cache(maxsize=1)
def get_store() -> PostgresStore:
    url = make_url(os.environ["DATABASE_URL"])
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    ssl = {"sslmode": "require"} if (url.host or "").endswith((".supabase.com", ".supabase.co")) else {}
    engine = create_engine(url, pool_pre_ping=True, connect_args=ssl, hide_parameters=True)
    return PostgresStore(engine)
