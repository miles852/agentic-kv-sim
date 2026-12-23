from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PreparedRequest:
    session_id: str
    turn_id: int
    input_ids: tuple[int, ...]
    input_digest: str
    input_source: str
    output_tokens: int
    arrival_s: float
    api_time_s: float
    wait_after_s: float | None

    @property
    def key(self):
        return self.session_id, self.turn_id


@dataclass(frozen=True)
class RequestResult:
    cached_tokens: int | None = None
    text: str | None = None


class ReplayBackend(Protocol):
    async def execute(self, request: PreparedRequest) -> RequestResult: ...
