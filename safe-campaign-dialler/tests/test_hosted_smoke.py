import os
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from app.hosted_smoke import check_opt_in, cleanup, identifiers, run_smoke
from app.models import Base, CallAttempt, Campaign, Lead, Workspace
from app.store import PostgresStore


class HostedSmokeTests(unittest.TestCase):
    def test_requires_explicit_project_and_opt_in(self):
        env = {
            "HOSTED_DEMO_SMOKE_OPT_IN": "YES_RUN_HOSTED_DEMO",
            "HOSTED_DEMO_PROJECT_REF": "abcdefghijklmnopqrst",
            "DATABASE_URL": "postgresql://postgres:secret@db.abcdefghijklmnopqrst.supabase.co/postgres",
        }
        with patch.dict(os.environ, env):
            check_opt_in()
            os.environ["DATABASE_URL"] = "postgresql://postgres:secret@db.otherproject.supabase.co/postgres"
            with self.assertRaises(SystemExit):
                check_opt_in()
            os.environ["DATABASE_URL"] = "postgresql://postgres.abcdefghijklmnopqrst:secret@aws-0-region.pooler.supabase.com:6543/postgres"
            with self.assertRaises(SystemExit):
                check_opt_in()
            os.environ["DATABASE_URL"] = "postgresql://postgres.abcdefghijklmnopqrst:secret@aws-0-region.pooler.supabase.com:5432/postgres"
            check_opt_in()
            os.environ["HOSTED_DEMO_SMOKE_OPT_IN"] = ""
            with self.assertRaises(SystemExit):
                check_opt_in()

    def test_run_and_cleanup_only_generated_rows(self):
        engine = create_engine(
            "sqlite:///:memory:",
            execution_options={"schema_translate_map": {"dialler": None}},
        )

        @event.listens_for(engine, "connect")
        def uuid_default(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.create_function("gen_random_uuid", 0, lambda: uuid4().hex)

        Base.metadata.create_all(engine)
        with engine.connect() as connection:
            self.assertEqual(connection.scalar(text("PRAGMA foreign_keys")), 1)
        store = PostgresStore(engine)
        run_id = UUID("00000000-0000-4000-8000-000000000091")
        unrelated_id = UUID("00000000-0000-4000-8000-000000000092")
        with Session(engine) as session, session.begin():
            session.add(Workspace(id=unrelated_id, available_seconds=123, call_cap=2))
        with patch("app.hosted_smoke.uuid4", return_value=run_id):
            run_smoke(store)
        campaign_id, lead_id, _, _ = identifiers(run_id)
        with Session(engine) as session:
            attempt = session.scalar(select(CallAttempt).where(CallAttempt.lead_id == lead_id))
            self.assertEqual(attempt.reserved_seconds, 60)
            self.assertEqual(attempt.charged_seconds, 45)
            self.assertEqual(session.get(Workspace, run_id).available_seconds, 15)
        cleanup(store, run_id)
        with Session(engine) as session:
            self.assertIsNone(session.get(Workspace, run_id))
            self.assertIsNone(session.get(Campaign, campaign_id))
            self.assertIsNone(session.get(Lead, lead_id))
            self.assertEqual(session.get(Workspace, unrelated_id).available_seconds, 123)
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
