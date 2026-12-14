import unittest
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.calling import calling_open
from app.fake_dialler import FakeDialler, FakeResult
from app.models import Base, CallAttempt, Campaign, DoNotCall, Lead, Workspace
from app.store import PostgresStore
from app.worker import Worker


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite:///:memory:",
            execution_options={"schema_translate_map": {"dialler": None}},
        )

        @event.listens_for(self.engine, "connect")
        def uuid_default(connection, _):
            connection.create_function("gen_random_uuid", 0, lambda: uuid4().hex)

        Base.metadata.create_all(self.engine)
        self.store = PostgresStore(self.engine)
        self.workspace_id = UUID("00000000-0000-4000-8000-000000000001")
        self.campaign_id = uuid4()
        self.lead_id = uuid4()
        self.now = datetime(2026, 12, 15, 4, 0, tzinfo=timezone.utc)  # 09:30 IST
        with Session(self.engine) as session, session.begin():
            session.add_all([
                Workspace(id=self.workspace_id, available_seconds=60, call_cap=1),
                Campaign(id=self.campaign_id, workspace_id=self.workspace_id, status="started"),
                Lead(id=self.lead_id, campaign_id=self.campaign_id,
                     phone_normalized="+12025550101", next_attempt_at=self.now),
            ])

    def tearDown(self):
        self.engine.dispose()

    def test_success_reserves_and_settles_once(self):
        dialler = FakeDialler([FakeResult("success", 45)])
        worker = Worker(self.store, dialler, lambda: self.now)
        self.assertEqual(worker.run_once(), 1)
        with Session(self.engine) as session:
            attempt = session.scalar(select(CallAttempt))
            self.assertEqual(attempt.status, "settled")
            self.assertEqual(attempt.charged_seconds, 45)
            self.assertEqual(session.get(Workspace, self.workspace_id).available_seconds, 15)
            self.assertEqual(session.get(Lead, self.lead_id).status, "completed")
            self.assertEqual(session.get(Campaign, self.campaign_id).status, "finished")
            self.assertEqual(dialler.dial(attempt.id, "+12025550101", 60), FakeResult("success", 45))
        self.assertFalse(self.store.settle(attempt.id, "success", 45, self.now))
        self.assertEqual(worker.run_once(), 0)
        self.assertEqual(len(dialler.delivered), 1)

    def test_temporary_failure_retries_after_backoff(self):
        dialler = FakeDialler([FakeResult("temporary_failure"), FakeResult("success", 20)])
        worker = Worker(self.store, dialler, lambda: self.now)
        self.assertEqual(worker.run_once(), 1)
        with Session(self.engine) as session:
            self.assertEqual(session.get(Workspace, self.workspace_id).available_seconds, 60)
            self.assertEqual(session.get(Lead, self.lead_id).status, "queued")
        self.assertEqual(worker.run_once(), 0)
        self.now += timedelta(seconds=30)
        self.assertEqual(worker.run_once(), 1)
        with Session(self.engine) as session:
            attempts = session.scalars(select(CallAttempt).order_by(CallAttempt.attempt_number)).all()
            self.assertEqual([a.attempt_number for a in attempts], [1, 2])
            self.assertEqual(session.get(Workspace, self.workspace_id).available_seconds, 40)

    def test_do_not_call_skips_without_reservation(self):
        with Session(self.engine) as session, session.begin():
            session.add(DoNotCall(workspace_id=self.workspace_id, phone_normalized="+12025550101"))
        self.assertEqual(Worker(self.store, FakeDialler(), lambda: self.now).run_once(), 0)
        with Session(self.engine) as session:
            self.assertEqual(session.get(Lead, self.lead_id).status, "skipped")
            self.assertIsNone(session.scalar(select(CallAttempt)))
            self.assertEqual(session.get(Workspace, self.workspace_id).available_seconds, 60)

    def test_dispatch_rechecks_new_do_not_call_entry(self):
        reservation = self.store.reserve(self.lead_id, self.now, 60)
        with Session(self.engine) as session, session.begin():
            session.add(DoNotCall(workspace_id=self.workspace_id, phone_normalized="+12025550101"))
        self.assertEqual(self.store.dispatch_gate(reservation.attempt_id, self.now), "do_not_call")
        with Session(self.engine) as session:
            self.assertEqual(session.get(CallAttempt, reservation.attempt_id).status, "cancelled")
            self.assertEqual(session.get(Lead, self.lead_id).status, "skipped")
            self.assertEqual(session.get(Workspace, self.workspace_id).available_seconds, 60)

    def test_dispatch_closing_time_releases_hold(self):
        reservation = self.store.reserve(self.lead_id, self.now, 60)
        closing = datetime(2026, 12, 15, 15, 30, tzinfo=timezone.utc)
        self.assertEqual(self.store.dispatch_gate(reservation.attempt_id, closing), "outside_hours")
        with Session(self.engine) as session:
            self.assertEqual(session.get(CallAttempt, reservation.attempt_id).status, "cancelled")
            self.assertEqual(session.get(Lead, self.lead_id).status, "queued")
            self.assertEqual(session.get(Workspace, self.workspace_id).available_seconds, 60)

    def test_unknown_keeps_hold(self):
        dialler = FakeDialler([FakeResult("unknown")])
        self.assertEqual(Worker(self.store, dialler, lambda: self.now).run_once(), 1)
        with Session(self.engine) as session:
            attempt = session.scalar(select(CallAttempt))
            self.assertEqual(attempt.status, "unknown")
            self.assertEqual(session.get(Lead, self.lead_id).status, "unresolved")
            self.assertEqual(session.get(Workspace, self.workspace_id).available_seconds, 0)
        self.assertIn(attempt.id, self.store.unresolved_attempt_ids())

    def test_calling_window_boundaries(self):
        self.assertFalse(calling_open(datetime(2026, 12, 15, 3, 29, tzinfo=timezone.utc)))
        self.assertTrue(calling_open(datetime(2026, 12, 15, 3, 30, tzinfo=timezone.utc)))
        self.assertTrue(calling_open(datetime(2026, 12, 15, 15, 29, tzinfo=timezone.utc)))
        self.assertFalse(calling_open(datetime(2026, 12, 15, 15, 30, tzinfo=timezone.utc)))


if __name__ == "__main__":
    unittest.main()
