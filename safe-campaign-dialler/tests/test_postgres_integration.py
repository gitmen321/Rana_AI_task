"""Real PostgreSQL races. TEST_DATABASE_URL must name local dialler_test."""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from app.fake_dialler import FakeDialler, FakeResult
from app.models import CallAttempt, Campaign, IdempotencyKey, Lead, Workspace
from app.store import PostgresStore
from app.worker import Worker


NOW = datetime(2030, 1, 1, 4, 0, tzinfo=timezone.utc)  # 09:30 IST
HEAD = "e62d91f3b08c"


def local_test_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.fail("TEST_DATABASE_URL is required for PostgreSQL integration tests")
    url = make_url(raw)
    if (url.drivername not in {"postgresql", "postgresql+psycopg"}
            or url.host not in {"localhost", "127.0.0.1", "::1"}
            or url.database != "dialler_test"):
        pytest.fail("Integration tests require local PostgreSQL database dialler_test")
    return raw


def engine_for(raw: str):
    url = make_url(raw).set(drivername="postgresql+psycopg")
    return create_engine(url, poolclass=NullPool, hide_parameters=True)


@pytest.fixture(scope="session")
def pg_url():
    raw = local_test_url()
    engine = engine_for(raw)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
            assert connection.scalar(text("SELECT current_database()")) == "dialler_test"
    finally:
        engine.dispose()
    return raw


@pytest.fixture
def pg_case(pg_url):
    engine = engine_for(pg_url)
    store = PostgresStore(engine)
    workspace_id = uuid4()
    campaign_ids = []
    lead_ids = []

    def seed(*, balance: int, cap: int, campaign_count: int, lead_count: int):
        with store.sessions.begin() as session:
            session.add(Workspace(id=workspace_id, available_seconds=balance, call_cap=cap))
            session.flush()
            for index in range(campaign_count):
                campaign_id = uuid4()
                campaign_ids.append(campaign_id)
                session.add(Campaign(id=campaign_id, workspace_id=workspace_id, status="started"))
                session.flush()
                for lead_index in range(lead_count):
                    lead_id = uuid4()
                    lead_ids.append(lead_id)
                    session.add(Lead(
                        id=lead_id, campaign_id=campaign_id,
                        phone_normalized=f"+999{index:02d}{lead_index:02d}{lead_id.int % 10**8:08d}",
                        next_attempt_at=NOW,
                    ))
        return store, workspace_id, campaign_ids, lead_ids

    yield seed

    with store.sessions.begin() as session:
        session.execute(delete(CallAttempt).where(CallAttempt.workspace_id == workspace_id))
        session.execute(delete(IdempotencyKey).where(IdempotencyKey.workspace_id == workspace_id))
        if campaign_ids:
            session.execute(delete(Lead).where(Lead.campaign_id.in_(campaign_ids)))
        session.execute(delete(Campaign).where(Campaign.workspace_id == workspace_id))
        session.execute(delete(Workspace).where(Workspace.id == workspace_id))
    engine.dispose()


class CountingDialler(FakeDialler):
    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.dispatches = []

    def dial(self, attempt_id, phone, max_seconds):
        with self.lock:
            self.dispatches.append(attempt_id)
            return super().dial(attempt_id, phone, max_seconds)


class ReserveBarrierStore:
    """Synchronize two workers at reserve; keep the winner's hold until loser checks."""

    def __init__(self, inner, barrier, loser_done, workspace_id):
        self.inner = inner
        self.barrier = barrier
        self.loser_done = loser_done
        self.workspace_id = workspace_id
        self.connection_pid = None
        self.observed_hold = None

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def reserve(self, lead_id, now, max_seconds):
        with self.inner.sessions() as session:
            self.connection_pid = session.scalar(select(func.pg_backend_pid()))
            self.barrier.wait(timeout=20)
            reservation = self.inner.reserve(lead_id, now, max_seconds)
            if reservation is None:
                with self.inner.sessions() as check:
                    balance = check.get(Workspace, self.workspace_id).available_seconds
                    held = check.scalar(select(func.count(CallAttempt.id)).where(
                        CallAttempt.workspace_id == self.workspace_id,
                        CallAttempt.status.in_(("reserved", "unknown")),
                    ))
                    self.observed_hold = (balance, held)
                self.loser_done.set()
            elif not self.loser_done.wait(timeout=20):
                raise AssertionError("Competing reservation did not finish")
            return reservation


def run_reservation_race(pg_url, workspace_id, lead_ids):
    barrier = threading.Barrier(2)
    loser_done = threading.Event()
    dialler = CountingDialler()
    engines = [engine_for(pg_url), engine_for(pg_url)]
    stores = [ReserveBarrierStore(PostgresStore(engine), barrier, loser_done, workspace_id)
              for engine in engines]
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(Worker(stores[i], dialler, lambda: NOW).process_lead, lead_ids[i])
                       for i in range(2)]
            results = [future.result(timeout=30) for future in futures]
        assert stores[0].connection_pid != stores[1].connection_pid
        observed = [store.observed_hold for store in stores if store.observed_hold is not None]
        assert len(observed) == 1
        return results, dialler, observed[0]
    finally:
        for engine in engines:
            engine.dispose()


def assert_one_call(store, workspace_id, lead_ids, initial_balance, dialler):
    with store.sessions() as session:
        workspace = session.get(Workspace, workspace_id)
        attempts = session.scalars(
            select(CallAttempt).where(CallAttempt.workspace_id == workspace_id)
        ).all()
        leads = session.scalars(select(Lead).where(Lead.id.in_(lead_ids))).all()
        assert len(attempts) == 1
        assert attempts[0].status == "settled"
        assert attempts[0].reserved_seconds == 60
        assert attempts[0].charged_seconds == 45
        assert attempts[0].outcome == "success"
        assert sum(lead.status == "completed" for lead in leads) == 1
        assert workspace.available_seconds == initial_balance - 45
        assert workspace.available_seconds >= 0
        assert session.scalar(select(func.count(CallAttempt.id)).where(
            CallAttempt.workspace_id == workspace_id,
            CallAttempt.status.in_(("reserved", "unknown")),
        )) == 0
    assert len(dialler.dispatches) == 1
    assert len(set(dialler.dispatches)) == 1


def test_credit_race_two_slots_one_reservation(pg_case, pg_url):
    store, workspace_id, _, leads = pg_case(balance=60, cap=2, campaign_count=1, lead_count=2)
    results, dialler, held_state = run_reservation_race(pg_url, workspace_id, leads)
    assert sorted(results) == [0, 1]
    assert held_state == (0, 1)
    assert_one_call(store, workspace_id, leads, 60, dialler)
    with store.sessions() as session:
        assert "waiting_credit" in {lead.status for lead in session.scalars(
            select(Lead).where(Lead.id.in_(leads))
        )}


def test_slot_race_across_campaigns(pg_case, pg_url):
    store, workspace_id, _, leads = pg_case(balance=120, cap=1, campaign_count=2, lead_count=1)
    results, dialler, held_state = run_reservation_race(pg_url, workspace_id, leads)
    assert sorted(results) == [0, 1]
    assert held_state == (60, 1)
    assert_one_call(store, workspace_id, leads, 120, dialler)
    with store.sessions() as session:
        assert "waiting_slot" in {lead.status for lead in session.scalars(
            select(Lead).where(Lead.id.in_(leads))
        )}


def test_same_lead_claimed_once(pg_case, pg_url):
    store, workspace_id, _, leads = pg_case(balance=120, cap=2, campaign_count=1, lead_count=1)
    results, dialler, held_state = run_reservation_race(pg_url, workspace_id, [leads[0], leads[0]])
    assert sorted(results) == [0, 1]
    assert held_state == (60, 1)
    assert_one_call(store, workspace_id, leads, 120, dialler)


def test_concurrent_start_replays_saved_response(pg_case, pg_url):
    store, workspace_id, campaigns, _ = pg_case(balance=60, cap=1, campaign_count=1, lead_count=0)
    campaign_id = campaigns[0]
    with store.sessions.begin() as session:
        session.get(Campaign, campaign_id).status = "draft"
    barrier = threading.Barrier(2)
    engines = [engine_for(pg_url), engine_for(pg_url)]
    try:
        def start(engine):
            with engine.connect() as connection:
                pid = connection.scalar(select(func.pg_backend_pid()))
                barrier.wait(timeout=20)
                result = PostgresStore(engine).start_campaign(workspace_id, campaign_id, "same-key")
                return pid, result

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(start, engine) for engine in engines]
            outcomes = [future.result(timeout=30) for future in futures]
        assert outcomes[0][0] != outcomes[1][0]
        assert {outcome[1][0] for outcome in outcomes} == {"accepted", "replay"}
        assert outcomes[0][1][1:] == outcomes[1][1][1:] == (
            202, {"campaign_id": str(campaign_id), "status": "started"}
        )
        with store.sessions() as session:
            assert session.get(Campaign, campaign_id).status == "started"
            assert session.get(Workspace, workspace_id).available_seconds == 60
            assert session.scalar(select(func.count(IdempotencyKey.id)).where(
                IdempotencyKey.workspace_id == workspace_id
            )) == 1
            assert session.scalar(select(func.count(CallAttempt.id)).where(
                CallAttempt.workspace_id == workspace_id
            )) == 0
    finally:
        for engine in engines:
            engine.dispose()


def test_duplicate_settlement_refunds_once(pg_case, pg_url):
    store, workspace_id, _, leads = pg_case(balance=60, cap=1, campaign_count=1, lead_count=1)
    reservation = store.reserve(leads[0], NOW, 60)
    assert reservation is not None
    with store.sessions() as session:
        assert session.get(Workspace, workspace_id).available_seconds == 0
        assert session.get(CallAttempt, reservation.attempt_id).status == "reserved"
    assert store.dispatch_gate(reservation.attempt_id, NOW) == "ready"
    dialler = CountingDialler()
    result = dialler.dial(reservation.attempt_id, reservation.phone, 60)
    assert result == FakeResult("success", 45)
    barrier = threading.Barrier(2)
    engines = [engine_for(pg_url), engine_for(pg_url)]
    try:
        def settle(engine):
            with engine.connect() as connection:
                pid = connection.scalar(select(func.pg_backend_pid()))
                barrier.wait(timeout=20)
                changed = PostgresStore(engine).settle(
                    reservation.attempt_id, result.outcome, result.seconds, NOW
                )
                return pid, changed

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(settle, engine) for engine in engines]
            outcomes = [future.result(timeout=30) for future in futures]
        assert outcomes[0][0] != outcomes[1][0]
        assert sorted(changed for _, changed in outcomes) == [False, True]
        assert not store.settle(reservation.attempt_id, "success", 45, NOW)
        assert_one_call(store, workspace_id, leads, 60, dialler)
    finally:
        for engine in engines:
            engine.dispose()
