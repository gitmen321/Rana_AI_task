import os
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.security import HTTPBasicCredentials
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import demo_workspace
from app.lead_csv import parse_leads
from app.models import Base, Campaign, Lead, Workspace
from app.store import PostgresStore


class UploadTests(unittest.TestCase):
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
        with Session(self.engine) as session, session.begin():
            session.add_all([
                Workspace(id=self.a, available_seconds=3600, call_cap=2),
                Workspace(id=self.b, available_seconds=3600, call_cap=2),
            ])

    def tearDown(self):
        self.engine.dispose()

    def test_deduplicated_upload_and_scoped_counts(self):
        phones, duplicates = parse_leads(
            b"phone\n+1 (202) 555-0101\n+12025550101\n+12025550102\n"
        )
        self.assertEqual(duplicates, 1)
        campaign_id = self.store.create_campaign(self.a, phones)
        self.assertEqual(
            self.store.get_campaign(self.a, campaign_id),
            {
                "campaign_id": str(campaign_id),
                "status": "draft",
                "total_leads": 2,
                "lead_counts": {"queued": 2},
            },
        )
        self.assertIsNone(self.store.get_campaign(self.b, campaign_id))

    def test_duplicate_lead_rolls_back_campaign(self):
        with self.assertRaises(IntegrityError):
            self.store.create_campaign(self.a, ["+12025550101", "+12025550101"])
        with Session(self.engine) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Campaign)), 0)
            self.assertEqual(session.scalar(select(func.count()).select_from(Lead)), 0)

    def test_invalid_csv_does_not_create_campaign(self):
        with self.assertRaisesRegex(ValueError, "Line 3"):
            parse_leads(b"phone\n+12025550101\ninvalid\n")
        with Session(self.engine) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Campaign)), 0)

    def test_demo_credentials_map_to_distinct_workspaces(self):
        with patch.dict(os.environ, {"DEMO_A_PASSWORD": "a-secret", "DEMO_B_PASSWORD": "b-secret"}):
            self.assertEqual(demo_workspace(HTTPBasicCredentials(username="demo-a", password="a-secret")), self.a)
            self.assertEqual(demo_workspace(HTTPBasicCredentials(username="demo-b", password="b-secret")), self.b)
            with self.assertRaises(HTTPException) as error:
                demo_workspace(HTTPBasicCredentials(username="demo-a", password="b-secret"))
            self.assertEqual(error.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
