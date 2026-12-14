from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class FakeResult:
    outcome: str
    seconds: int = 0


class FakeDialler:
    """Deterministic process-local simulator; attempt IDs deduplicate delivery."""

    def __init__(self, results: list[FakeResult] | None = None):
        self.results = list(results or [])
        self.delivered: dict[UUID, FakeResult] = {}

    def dial(self, attempt_id: UUID, phone: str, max_seconds: int) -> FakeResult:
        if attempt_id in self.delivered:
            return self.delivered[attempt_id]
        result = self.results.pop(0) if self.results else FakeResult("success", min(45, max_seconds))
        if result.outcome not in {"success", "temporary_failure", "no_answer", "unknown"}:
            raise ValueError("Invalid fake result")
        if result.seconds < 0 or result.seconds > max_seconds:
            raise ValueError("Fake result exceeds duration bound")
        if result.outcome != "success" and result.seconds != 0:
            raise ValueError("Unconnected fake call cannot be charged")
        self.delivered[attempt_id] = result
        return result

    def lookup(self, attempt_id: UUID) -> FakeResult | None:
        result = self.delivered.get(attempt_id)
        return result if result is not None and result.outcome != "unknown" else None

    def resolve(self, attempt_id: UUID, result: FakeResult) -> None:
        """Supply a confirmed outcome for a previously unknown fake delivery."""
        if attempt_id not in self.delivered or self.delivered[attempt_id].outcome != "unknown":
            raise ValueError("Attempt is not unknown")
        self.delivered[attempt_id] = result
