"""Records what happens while one question is answered."""

import secrets
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class Step:
    name: str
    # One of Langfuse's observation types.
    type: str
    parent_id: str = ""
    input: object = None
    output: object = None
    model: str = ""
    options: Mapping[str, float] = field(default_factory=dict)
    error: str = ""
    id: str = field(default_factory=lambda: secrets.token_hex(8))
    # In nanoseconds since 1970, like the format they are sent in. 0: not yet.
    started: int = field(default_factory=time.time_ns)
    first_output: int = 0
    ended: int = 0


class Trace:
    """The steps of one question. A step that starts during another one belongs to it."""

    def __init__(self) -> None:
        self.id = secrets.token_hex(16)
        self.steps: list[Step] = []
        self.conversation = ""
        self.details: dict[str, str] = {}
        self._open: list[Step] = []

    @contextmanager
    def step(
        self,
        name: str,
        type: str,
        input: object = None,
        model: str = "",
        options: Mapping[str, float] | None = None,
    ) -> Iterator[Step]:
        parent_id = self._open[-1].id if self._open else ""
        step = Step(name, type, parent_id, input, model=model, options=options or {})
        self.steps.append(step)
        self._open.append(step)
        try:
            yield step
        except GeneratorExit:
            step.error = "The visitor left before the answer was finished."
            raise
        except Exception as error:
            step.error = str(error) or error.__class__.__name__
            raise
        finally:
            step.ended = time.time_ns()
            self._open.remove(step)
