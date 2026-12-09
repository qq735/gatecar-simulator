"""Business contracts v1. Standard library only; the kernel stays domain-free."""
from dataclasses import dataclass
from typing import Callable, Protocol
import math


def positive_seconds(value):
    if type(value) not in (float, int):
        return False
    try:
        return math.isfinite(value) and value > 0
    except OverflowError:
        return False


class Engine(Protocol):
    def reset(self, config: dict, scene: dict) -> None: ...
    def sample(self, now_s: float) -> dict: ...
    def advance(self, dt_s: float, command: dict) -> None: ...
    def snapshot(self) -> dict: ...
    def close(self) -> None: ...


class SessionPort(Protocol):
    """simulation.session@1: public surface consumed by official drivers/commands.

    V1 compatibility helpers are optional; transports reject unsupported legacy
    operations clearly rather than inspecting a replacement session's internals.
    """
    dt_s: float
    state: str
    definition: object
    selection: dict
    config: dict
    scene: dict
    def reset(self, config=None, scene=None) -> dict: ...
    def run(self) -> None: ...
    def pause(self) -> None: ...
    def step(self, command=None, *, dt_s=None) -> dict: ...
    def prepare_run(self, ticks, command=None) -> dict: ...
    def advance(self, owner, command=None) -> dict: ...
    def snapshot(self) -> dict: ...
    def claim_driver(self, owner) -> None: ...
    def finish_driver(self, owner) -> dict: ...
    def reconfigure(self, **changes) -> dict: ...
    def recording_snapshot(self) -> dict: ...
    def describe_scene(self) -> dict: ...
    def execution_diagnostics(self) -> dict: ...
    def close(self) -> None: ...


class ApplicationHost(Protocol):
    def run(self) -> None: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class EngineDefinition:
    create: Callable[[], Engine]
    steps_s: tuple[float, ...] = (.005,)
    contract: str = 'gatecar.engine.v1'

    def __post_init__(self):
        if self.contract != 'gatecar.engine.v1' or not callable(self.create):
            raise ValueError('Invalid engine definition')
        values = tuple(self.steps_s)
        if not values or any(not positive_seconds(x) for x in values):
            raise ValueError('Engine steps must be finite positive seconds')
        object.__setattr__(self, 'steps_s', values)


def timestep(value, definition):
    if not positive_seconds(value) or value not in definition.steps_s:
        raise ValueError('Unsupported engine timestep')
    return float(value)
