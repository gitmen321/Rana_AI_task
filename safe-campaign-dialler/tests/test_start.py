import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException, Response
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Base, Campaign, IdempotencyKey, Workspace
from app.routers.campaigns import start_campaign
from app.store import PostgresStore


class StartTests(unittest.TestCase):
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
        self.a = UUID("00000000-0000-4000-8000-000000000001")
        self.b = UUID("00000000-0000-4000-8000-000000000002")
        self.campaign_a = uuid4()
        self.other_a = uuid4()
        self.campaign_b = uuid4()
        with Session(self.engine) as session, session.begin():
            session.add_all([
                Workspace(id=self.a, available_seconds=3600, call_cap=2),
                Workspace(id=self.b, available_seconds=3600, call_cap=2),
                Campaign(id=self.campaign_a, workspace_id=self.a),
                Campaign(id=self.other_a, workspace_id=self.a),
                Campaign(id=self.campaign_b, workspace_id=self.b),
            ])

    def tearDown(self):
        self.engine.dispose()

    def test_first_start_and_replay_saved_response(self):
        first = self.store.start_campaign(self.a, self.campaign_a, "request-1")
        self.assertEqual(first, (
            "accepted", 202,
            {"campaign_id": str(self.campaign_a), "status": "started"},
        ))
        with Session(self.engine) as session, session.begin():
            campaign = session.get(Campaign, self.campaign_a)
            self.assertEqual(campaign.status, "started")
            campaign.status = "running"

        self.assertEqual(
            self.store.start_campaign(self.a, self.campaign_a, "request-1"),
            ("replay", first[1], first[2]),
        )
        with Session(self.engine) as session:
            self.assertEqual(len(session.scalars(select(IdempotencyKey)).all()), 1)
            self.assertEqual(session.get(Campaign, self.campaign_a).status, "running")

    def test_same_key_different_campaign_conflicts(self):
        self.store.start_campaign(self.a, self.campaign_a, "request-1")
        self.assertEqual(
            self.store.start_campaign(self.a, self.other_a, "request-1"),
            ("conflict", None, None),
        )
        with Session(self.engine) as session:
            self.assertEqual(session.get(Campaign, self.other_a).status, "draft")

    def test_different_keys_do_not_restart_campaign(self):
        self.store.start_campaign(self.a, self.campaign_a, "request-1")
        with Session(self.engine) as session, session.begin():
            session.get(Campaign, self.campaign_a).status = "running"
        self.assertEqual(
            self.store.start_campaign(self.a, self.campaign_a, "request-2")[0:2],
            ("accepted", 202),
        )
        with Session(self.engine) as session:
            self.assertEqual(session.get(Campaign, self.campaign_a).status, "running")
            self.assertEqual(len(session.scalars(select(IdempotencyKey)).all()), 2)

    def test_workspace_isolation(self):
        self.assertEqual(
            self.store.start_campaign(self.b, self.campaign_a, "request-1"),
            ("not_found", None, None),
        )
        self.assertEqual(
            self.store.start_campaign(self.a, uuid4(), "request-1"),
            ("not_found", None, None),
        )
        self.assertEqual(self.store.start_campaign(self.a, self.campaign_a, "shared")[0], "accepted")
        self.assertEqual(self.store.start_campaign(self.b, self.campaign_b, "shared")[0], "accepted")

    def test_unique_workspace_key_constraint(self):
        with self.assertRaises(IntegrityError):
            with Session(self.engine) as session, session.begin():
                for campaign_id in (self.campaign_a, self.other_a):
                    session.add(IdempotencyKey(
                        workspace_id=self.a,
                        request_key="duplicate",
                        campaign_id=campaign_id,
                        response_status=202,
                        response_body={"status": "started"},
                    ))

    def test_router_maps_results_and_rejects_blank_key(self):
        response = Response()
        with patch("app.routers.campaigns.get_store", return_value=self.store):
            body = start_campaign(self.campaign_a, response, "request-1", self.a)
            self.assertEqual(response.status_code, 202)
            self.assertEqual(body["status"], "started")
            with self.assertRaises(HTTPException) as blank:
                start_campaign(self.campaign_a, Response(), "   ", self.a)
            self.assertEqual(blank.exception.status_code, 400)
            with self.assertRaises(HTTPException) as foreign:
                start_campaign(self.campaign_a, Response(), "request-2", self.b)
            self.assertEqual(foreign.exception.status_code, 404)
            with self.assertRaises(HTTPException) as conflict:
                start_campaign(self.other_a, Response(), "request-1", self.a)
            self.assertEqual(conflict.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
