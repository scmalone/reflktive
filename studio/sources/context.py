from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RenderContext:
    """Everything a widget needs beyond its own config, threaded through
    canvas composition. U4 passes this into widgets; U1 only carries it."""

    now: float = 0.0
    sources: dict = field(default_factory=dict, hash=False)
    # U23: region index -> timer view (`studio.timers.TimerStore.view`) for
    # the displayed scene's timer regions.
    timers: dict = field(default_factory=dict, hash=False)

    @staticmethod
    def empty() -> "RenderContext":
        return RenderContext()
