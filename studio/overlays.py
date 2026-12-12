"""Scene-level overlay markup drawn over every displayed scene.

In order: the service status headline (U27) over the right half, the
full-canvas interrupt notice while an agent waits for input, and the toast
strip (a timer, an outage, a sports event, or an agent that finished work).
"""
from __future__ import annotations

import html
import re
from typing import Optional

from studio import service_alert
from studio.display import TIER_AGENT_WAITING


def _toast_hex(value: object) -> Optional[str]:
    """A toast color reaches inline CSS, so exactly six hex digits or None."""
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{6}", value):
        return value.lower()
    return None


class Overlays:
    def __init__(self, display, registry, timers):
        self.display = display
        self.registry = registry
        self.timers = timers

    def html(self, scene) -> str:
        """Overlay markup inside `.canvas`. The status headline comes first,
        then the interrupt notice (so it draws on top) while the
        agent-waiting tier claims, then the toast strip. The displayed `scene`
        is passed in by the caller: the toast needs its regions, and calling
        `display.displayed_scene()` here again would record the ladder trace
        a second time."""
        markup = self.status_alert_html()
        if self.display.trace()["tier"] == TIER_AGENT_WAITING:
            markup += self.interrupt_notice_html()
        markup += self.work_toast_html(scene)
        return markup

    def interrupt_notice_html(self) -> str:
        notice = self.display.interrupt_notice()
        if notice is None:
            return ""
        label = notice["session_name"] or notice["source"]
        meta = " · ".join(
            part for part in (notice["harness"], notice["model"]) if part
        )
        meta_html = (
            f'<div class="interrupt-meta">{html.escape(meta)}</div>' if meta else ""
        )
        return (
            '<div class="interrupt-notice">'
            '<div class="interrupt-title">Agent needs input</div>'
            f'<div class="interrupt-name">{html.escape(label)}</div>'
            f"{meta_html}</div>"
        )

    def _service_status_snapshot(self):
        return self.registry.snapshots().get("service_status")

    def status_alert_html(self) -> str:
        """U27: the right-half service status headline while a tracked
        service has a problem (owner 1A: an overlay, not a rule)."""
        if not self.display.settings["status_alert_enabled"]:
            return ""
        snapshot = self._service_status_snapshot()
        if snapshot is None:
            return ""
        return service_alert.overlay_html(snapshot.data, self.registry.clock(), snapshot.updated_at)

    def sports_toast_html(self, scene) -> str:
        """U28: the newest goal/final event still inside the toast window,
        in the team's color, unless a sports_scores region is on screen."""
        settings = self.display.settings
        goal_on = settings["scores_goal_toast_enabled"]
        final_on = settings["scores_final_toast_enabled"]
        if not goal_on and not final_on:
            return ""
        snapshot = self.registry.snapshots().get("sports_scores")
        if snapshot is None or not isinstance(snapshot.data, dict):
            return ""
        events = snapshot.data.get("events")
        if not isinstance(events, list):
            return ""
        now = self.registry.clock()
        window = settings["toast_seconds"]
        newest = None
        for event in events:
            if not isinstance(event, dict):
                continue
            kind = event.get("kind")
            if kind not in ("goal", "final"):
                continue
            if (kind == "goal" and not goal_on) or (kind == "final" and not final_on):
                continue
            at = event.get("at")
            if isinstance(at, bool) or not isinstance(at, (int, float)):
                continue
            if not 0 <= now - at < window:
                continue
            if newest is None or at > newest.get("at", 0):
                newest = event
        if newest is None:
            return ""
        if any(getattr(region, "widget", None) == "sports_scores" for region in scene.regions):
            return ""
        text = newest.get("text")
        if not isinstance(text, str):
            return ""
        color = _toast_hex(newest.get("color"))
        style = f' style="--team:#{color}"' if color else ""
        logo = newest.get("logo")
        img = (f'<img class="sports-toast-logo" src="{html.escape(logo)}">'
               if isinstance(logo, str) and logo else "")
        return f'<div class="work-toast sports-toast"{style}>{img}{html.escape(text)}</div>'

    def work_toast_html(self, scene) -> str:
        settings = self.display.settings
        # A timer notice (U23, decision 3A) is governed by the timer's own
        # `toast` setting, not the Alerts switch, and shares the strip.
        timer_notice = self.timers.notice(self.registry.clock(), settings["toast_seconds"])
        if timer_notice is not None:
            return f'<div class="work-toast">{html.escape(timer_notice)}</div>'
        # U27: a new major outage takes the strip over agent work, with its
        # own switch.
        if settings["status_toast_enabled"]:
            snapshot = self._service_status_snapshot()
            outage = service_alert.toast_text(
                snapshot.data if snapshot is not None else None,
                self.registry.clock(),
                settings["toast_seconds"],
            )
            if outage is not None:
                return f'<div class="work-toast status-toast">{html.escape(outage)}</div>'
        # U28: goal and final toasts, suppressed while the widget is on screen.
        sports = self.sports_toast_html(scene)
        if sports:
            return sports
        toast = self.display.toast_notice()
        if not toast["active"]:
            return ""
        name = toast["session_name"]
        text = name if name else "an agent session"
        return (
            '<div class="work-toast">'
            f"{html.escape(text)} finished work</div>"
        )
