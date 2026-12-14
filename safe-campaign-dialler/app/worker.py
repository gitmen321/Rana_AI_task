import logging
import time
from datetime import datetime, timezone
from typing import Callable
from uuid import UUID

from app.calling import calling_open, next_open
from app.fake_dialler import FakeDialler, FakeResult
from app.store import PostgresStore, get_store


logger = logging.getLogger(__name__)


class Worker:
    def __init__(
        self,
        store: PostgresStore,
        dialler: FakeDialler,
        clock: Callable[[], datetime],
        max_seconds: int = 60,
        campaign_id: UUID | None = None,
    ):
        if max_seconds <= 0:
            raise ValueError("max_seconds must be positive")
        self.store = store
        self.dialler = dialler
        self.clock = clock
        self.max_seconds = max_seconds
        self.campaign_id = campaign_id

    def run_once(self) -> int:
        now = self.clock()
        if not calling_open(now):
            return 0
        return sum(
            self.process_lead(lead_id)
            for lead_id in self.store.due_lead_ids(now, campaign_id=self.campaign_id)
        )

    def process_lead(self, lead_id: UUID) -> int:
        reservation = self.store.reserve(lead_id, self.clock(), self.max_seconds)
        if reservation is None:
            return 0
        logger.info("reserved attempt_id=%s", reservation.attempt_id)
        gate = self.store.dispatch_gate(reservation.attempt_id, self.clock())
        if gate != "ready":
            logger.info("dispatch deferred attempt_id=%s reason=%s", reservation.attempt_id, gate)
            return 0
        try:
            result = self.dialler.dial(
                reservation.attempt_id, reservation.phone, reservation.max_seconds
            )
        except TimeoutError:
            result = FakeResult("unknown")
        if result.outcome == "unknown":
            result = self.dialler.lookup(reservation.attempt_id) or result
        self.store.settle(reservation.attempt_id, result.outcome, result.seconds, self.clock())
        logger.info("settled attempt_id=%s outcome=%s", reservation.attempt_id, result.outcome)
        return 1

    def reconcile(self, attempt_id: UUID) -> bool:
        result = self.dialler.lookup(attempt_id)
        if result is None:
            return False
        return self.store.settle(attempt_id, result.outcome, result.seconds, self.clock())

    def run_forever(self) -> None:
        while True:
            processed = self.run_once()
            now = self.clock()
            if not calling_open(now):
                time.sleep(max(1, (next_open(now) - now).total_seconds()))
            elif processed == 0:
                time.sleep(5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    worker = Worker(get_store(), FakeDialler(), lambda: datetime.now(timezone.utc))
    unresolved = worker.store.unresolved_attempt_ids()
    for attempt_id in unresolved:
        logger.warning("unresolved attempt_id=%s; manual reconciliation required", attempt_id)
    worker.run_forever()
