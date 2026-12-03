"""Fixture pull sources behind `--demo-sources` (decision 4A).

Not real data: every source steps with the injected clock so a viewer can
see updates land and values change. They never run unless main.py is
started with the flag. U15: the weather fixture emits the real source's
payload data keys. U26: those keys are (temperature, condition, is_day,
wind_mph, place) plus the daily range; the condition steps through day and
night scenes so a viewer sees the sky change. U17: the push fixture emits
a pushed dataset's envelope (title, fields) as `push:demo`; a `push_data`
region set to `dataset=demo` shows it. U25: the news fixture emits the real
source's `stories` list with synthetic headlines.
"""
from __future__ import annotations

import time

WEATHER_DEMO = (
    # (condition, is_day, temperature) — day clear, day rain, night storm.
    ("clear", True, 84.0),
    ("showers", True, 61.0),
    ("thunderstorm", False, 66.0),
)
PUSH_NOTES = ("steady", "rising", "falling")


class DemoWeatherSource:
    source_id = "weather"
    interval_seconds = 10
    stale_after = 300

    def __init__(self, clock=time.time):
        self._clock = clock

    def poll(self):
        step = int(self._clock() // 10)
        condition, is_day, temperature = WEATHER_DEMO[step % 3]
        return {
            "kind": "update",
            "payload": {
                "temperature": temperature,
                "condition": condition,
                "is_day": is_day,
                "wind_mph": 4 + step % 9,
                "place": "Austin",
                "temp_hi": float(70 + step % 25),
                "temp_lo": float(52 + step % 25),
            },
        }


class DemoAiUsageSource:
    source_id = "ai_usage"
    interval_seconds = 5
    stale_after = 300

    def __init__(self, clock=time.time):
        self._clock = clock

    def poll(self):
        # U11 ring shape: two synthetic providers, one window each plus a
        # balance (exercises the balance ring the live tool may not emit).
        step = int(self._clock() // 5)
        return {
            "kind": "update",
            "payload": {
                "rings": [
                    {"provider": "codex", "window": "five_hour", "label": "5h",
                     "percent": (step * 7) % 101},
                    {"provider": "codex", "window": "seven_day", "label": "7d",
                     "percent": (step * 3 + 35) % 101},
                    {"provider": "claude", "window": "five_hour", "label": "5h",
                     "percent": (step * 5 + 62) % 101},
                    {"provider": "claude", "window": "balance", "label": "Balance",
                     "percent": (step * 2 + 80) % 101},
                ]
            },
        }


class DemoPushSource:
    source_id = "push:demo"
    interval_seconds = 5
    stale_after = 300

    def __init__(self, clock=time.time):
        self._clock = clock

    def poll(self):
        # The same envelope a local program POSTs to /events (U17).
        step = int(self._clock() // 5)
        return {
            "kind": "update",
            "payload": {
                "title": "Demo",
                "fields": {"value": step, "note": PUSH_NOTES[step % 3]},
            },
        }


class DemoSystemSource:
    source_id = "system"
    interval_seconds = 5
    stale_after = 30

    def __init__(self, clock=time.time):
        self._clock = clock

    def poll(self):
        # The real source's payload shape (U19): five metrics, same keys.
        # Memory steps across the 85 warn line so a demo viewer sees a tile
        # change color; network rates are fixed stand-ins (no history to
        # difference against).
        step = int(self._clock() // 5)
        memory = 70 + (step * 5) % 30
        return {
            "kind": "update",
            "payload": {
                "metrics": {
                    "cpu": {"percent": 30 + (step * 7) % 60, "cores": 15},
                    "memory": {
                        "percent": memory,
                        "used_gb": round(memory * 0.32, 1),
                        "total_gb": 32.0,
                    },
                    "battery": {"percent": 65, "plugged": False, "minutes_left": 159},
                    "disk": {"percent": 26.1, "free_gb": 690.2, "total_gb": 994.7},
                    "network": {"down_bps": 1250000.0, "up_bps": 2300.0},
                }
            },
        }


class DemoNewsSource:
    source_id = "news"
    interval_seconds = 30
    stale_after = 300

    def __init__(self, clock=time.time):
        self._clock = clock

    def poll(self):
        # The real source's payload shape (U25). Synthetic headlines only;
        # ages run from 2 minutes to 2 days off the injected clock. One story
        # has no summary and one headline is long enough to wrap.
        now = self._clock()
        stories = [
            ("ars", "Ars Technica", "Demo lab builds a quieter desk fan", "It runs at half the noise of last year's model.", 120),
            ("electrek", "Electrek", "Demo EV maker trims its long-range sedan price", "The cut applies to cars already on dealer lots.", 900),
            ("ars", "Ars Technica", "Demo study finds tabs stay open for weeks", None, 3 * 3600),
            ("electrek", "Electrek", "Demo charging network adds two hundred stalls along the northern corridor this autumn", "Most of the new stalls are rated for high power.", 5 * 3600),
            ("ars", "Ars Technica", "Demo probe sends its first clear photos", "Engineers say the camera survived the long cruise.", 9 * 3600),
            ("electrek", "Electrek", "Demo e-bike brand recalls a batch of chargers", "Owners can request a free replacement online.", 20 * 3600),
            ("ars", "Ars Technica", "Demo browser ships a smaller download", "The installer lost a third of its size.", 30 * 3600),
            ("electrek", "Electrek", "Demo utility pilots home battery sharing", "A few hundred homes signed up in the first week.", 2 * 86400),
        ]
        return {
            "kind": "update",
            "payload": {
                "stories": [
                    {"feed": feed, "source": source, "title": title, "summary": summary, "published": now - age}
                    for feed, source, title, summary, age in stories
                ],
                "feeds": {
                    "ars": {"ok": True, "error": None},
                    "electrek": {"ok": True, "error": None},
                },
            },
        }


class DemoSportsSource:
    source_id = "sports_scores"
    interval_seconds = 5
    stale_after = 300

    def __init__(self, clock=time.time):
        self._clock = clock

    def poll(self):
        # The real SD at ATX shape (U28): the comeback from 0-3, cycling on
        # the injected clock every 5 s through 73', the 86' equalizer and
        # FT. Logos are None so the color disc with the abbreviation draws.
        step = int(self._clock() // 5) % 3
        goals = {
            0: "Ramírez 66' · Musovski 58' · Vázquez 12'",
            1: "Ramírez 86' · Ramírez 82' · Musovski 58'",
            2: "Ramírez 86' · Ramírez 82' · Musovski 58'",
        }[step]
        clock, state, atx, sd = ("86'", "in", "3", "3") if step >= 1 else ("73'", "in", "1", "3")
        if step == 2:
            state, clock = "post", "FT"
        return {
            "kind": "update",
            "payload": {
                "failing_since": None,
                "teams": [
                    {"key": "atx", "label": "Austin FC", "sport": "soccer",
                     "game": {"id": "demo-atx-sd", "state": state, "start": None,
                              "clock": clock,
                              "second": goals,
                              "away": {"abbr": "SD", "name": "San Diego FC", "record": "8-8-11",
                                       "score": sd, "color": "697a7c", "logo": None,
                                       "followed": False},
                              "home": {"abbr": "ATX", "name": "Austin FC", "record": "7-10-10",
                                       "score": atx, "color": "00b140", "logo": None,
                                       "followed": True}},
                     "last": {"result": "W", "us": "2", "them": "1", "opponent": "Sporting KC",
                              "home": False, "start": 0},
                     "next": None},
                    {"key": "phx", "label": "Suns", "sport": "basketball",
                     "game": None, "last": None, "next": None},
                ],
                "events": [],
            },
        }


def demo_sources(clock=time.time) -> list:
    """One changing source per data shape: weather, ai_usage, push:demo,
    system, news, sports_scores."""
    return [
        DemoWeatherSource(clock),
        DemoAiUsageSource(clock),
        DemoPushSource(clock),
        DemoSystemSource(clock),
        DemoNewsSource(clock),
        DemoSportsSource(clock),
    ]
