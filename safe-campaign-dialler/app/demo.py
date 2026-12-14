"""One deterministic fake call against the local Compose PostgreSQL database."""

import os
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy.engine import make_url
from sqlalchemy import select

from app.auth import DEMO_WORKSPACES
from app.fake_dialler import FakeDialler, FakeResult
from app.models import Lead
from app.store import get_store
from app.worker import Worker


def main() -> None:
    url = make_url(os.environ["DATABASE_URL"])
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "dialler":
        raise SystemExit("Demo requires the local dialler database")
    store = get_store()
    workspace_id = DEMO_WORKSPACES["demo-a"][1]
    campaign_id = store.create_campaign(workspace_id, ["+12025550101"])
    store.start_campaign(workspace_id, campaign_id, f"demo-{uuid4()}")
    fixed_time = datetime(2030, 1, 1, 4, 0, tzinfo=timezone.utc)  # 09:30 IST
    worker = Worker(store, FakeDialler([FakeResult("success", 45)]), lambda: fixed_time)
    with store.sessions() as session:
        lead_id = session.scalar(select(Lead.id).where(Lead.campaign_id == campaign_id))
    processed = worker.process_lead(lead_id)
    print({"campaign_id": str(campaign_id), "processed": processed,
           "status": store.get_campaign(workspace_id, campaign_id)})


if __name__ == "__main__":
    main()
