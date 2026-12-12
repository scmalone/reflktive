"""Sports scores widget (U28): the scorebug and the between-games card from
the built-in `sports_scores` source.

One game at a time: games in their live window (`pre` or `in`) first, in
the source's `TEAMS` order; finals only when nothing is live; more than one
candidate pages on `floor(now / PAGE_SECONDS)` (system health's clean cut).
With no game at all, the last/next card. One markup serves both widths:
`data-layout` switches the CSS between the full scorebug (huge score in the
middle) and the mockup's stacked half (sides as rows with the points at the
right, clock and second line at the bottom), and between the full card
(last + next + the other team's next on a soft third line) and the half
card's two stacked next blocks. A soccer draw at `post` dims neither side;
otherwise the trailing side dims.

Text only. Stale, error and unavailable come from `studio.widgets.state`
like every sourced kind. Snapshot data is untrusted: every value is
type-checked, colors are re-validated as exactly six hex digits (they reach
inline CSS), and every text value is escaped once.
"""
from __future__ import annotations

import html
import re
import time

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.sports_scores import PAGE_SECONDS

_HEX = re.compile(r"\A[0-9a-fA-F]{6}\Z")
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


_FIT_NEXT = """<script>
(() => {
    const card = document.currentScript.parentElement;
    const half = card.closest(".sports-fill").dataset.layout === "half";
    const selector = half ? ".sports-meta" : ".sports-next .sports-line";
    for (const line of card.querySelectorAll(selector)) {
        if (line.scrollWidth <= line.clientWidth) continue;
        let low = 16;
        let high = parseFloat(getComputedStyle(line).fontSize);
        line.style.fontSize = low + "px";
        if (line.scrollWidth > line.clientWidth) {
            line.setAttribute("data-wrap", "");
            continue;
        }
        while (low + 1 < high) {
            const size = Math.floor((low + high) / 2);
            line.style.fontSize = size + "px";
            if (line.scrollWidth <= line.clientWidth) low = size;
            else high = size;
        }
        line.style.fontSize = low + "px";
    }
})();
</script>"""


def render_sports_scores(
    region: Region, context: RenderContext | None = None, width_percent: int = 100
) -> str:
    layout = "full" if width_percent >= 100 else "half"
    root = f'<div class="w-inner mode-{region.sizeMode} sports-fill" data-layout="{layout}">'
    snapshot = context.sources.get("sports_scores") if context is not None else None
    if snapshot is None:
        return root + _empty("Scores not loaded yet") + "</div>"
    data = snapshot.data if isinstance(snapshot.data, dict) else {}
    teams = _teams(data)
    if teams is None:
        return root + _empty("No scores data") + "</div>"

    now = context.now if context is not None else 0.0
    games = [g for g in (_game(t.get("game")) for t in teams) if g is not None]
    live = [g for g in games if g["state"] in ("pre", "in")]
    pool = live or [g for g in games if g["state"] == "post"]
    if pool:
        page = int(now // PAGE_SECONDS) % len(pool) if len(pool) > 1 else 0
        return root + _bug(pool[page]) + "</div>"
    return root + _card(teams, layout) + "</div>"


def _empty(text: str) -> str:
    return f'<div class="sports-empty">{html.escape(text)}</div>'


def _hex(value: object) -> str | None:
    if isinstance(value, str) and _HEX.match(value):
        return value.lower()
    return None


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _teams(data: dict) -> list[dict] | None:
    raw = data.get("teams")
    if not isinstance(raw, list):
        return None
    teams = [t for t in raw if isinstance(t, dict)]
    return teams or None


def _side(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    abbr = _str(raw.get("abbr"))
    if abbr is None:
        return None
    return {
        "abbr": abbr,
        "name": _str(raw.get("name")) or abbr,
        "record": _str(raw.get("record")),
        "score": raw.get("score") if isinstance(raw.get("score"), str) else "",
        "color": _hex(raw.get("color")),
        "logo": _str(raw.get("logo")),
    }


def _game(raw: object) -> dict | None:
    if not isinstance(raw, dict) or raw.get("state") not in ("pre", "in", "post"):
        return None
    away, home = _side(raw.get("away")), _side(raw.get("home"))
    if away is None or home is None:
        return None
    return {
        "state": raw["state"],
        "clock": raw.get("clock") if isinstance(raw.get("clock"), str) else "",
        "second": _str(raw.get("second")) or "",
        "away": away, "home": home,
    }


def _bug(game: dict) -> str:
    dim = ""
    if game["state"] == "post":
        away, home = _points(game["away"]["score"]), _points(game["home"]["score"])
        if away is not None and home is not None and away != home:
            dim = "away" if away < home else "home"
    return (
        '<div class="sports-bug">'
        + _side_html(game["away"], dim == "away")
        + _mid(game)
        + _side_html(game["home"], dim == "home")
        + "</div>"
    )


def _points(score: str) -> float | None:
    try:
        return float(score)
    except ValueError:
        return None


def _side_html(entry: dict, dim: bool) -> str:
    attrs = " data-dim" if dim else ""
    attrs += _team_attrs(entry["color"])
    record = (f'{html.escape(entry["name"])} · {html.escape(entry["record"])}'
              if entry["record"] else html.escape(entry["name"]))
    return (
        f'<div class="sports-side"{attrs}>'
        f"{_mark(entry['abbr'], entry['logo'])}"
        f'<div class="sports-abbr">{html.escape(entry["abbr"])}</div>'
        f'<div class="sports-record">{record}</div>'
        f'<div class="sports-pts">{html.escape(entry["score"])}</div>'
        "</div>"
    )


def _team_attrs(color: str | None) -> str:
    return f' style="--team:#{color}"' if color else " data-neutral"


def _mark(abbr: str, logo: str | None) -> str:
    """The logo image over the abbreviation disc; the abbreviation is the
    fallback text when there is no cached logo."""
    image = (f'<img src="{html.escape(logo)}" alt="{html.escape(abbr)}">' if logo else "")
    return f'<div class="sports-mark">{image}{html.escape(abbr)}</div>'


def _mid(game: dict) -> str:
    away, home = game["away"]["score"], game["home"]["score"]
    drawn = away and home and game["state"] != "pre"
    score = f"{html.escape(away)}–{html.escape(home)}" if drawn else ""
    second = (f'<div class="sports-second">{html.escape(game["second"])}</div>'
              if game["second"] else "")
    return (
        '<div class="sports-mid">'
        f'<div class="sports-score">{score}</div>'
        f'<div class="sports-clock">{html.escape(game["clock"])}</div>'
        f"{second}</div>"
    )


# --- last/next card ---


def _next(entry: dict) -> dict | None:
    raw = entry.get("next")
    if not isinstance(raw, dict):
        return None
    start = raw.get("start")
    if isinstance(start, bool) or not isinstance(start, (int, float)):
        return None
    return {
        "start": float(start),
        "opponent": _str(raw.get("opponent")) or "",
        "home": raw.get("home") is True,
        "venue": _str(raw.get("venue")),
        "preseason": raw.get("preseason") is True,
        **_opponent(raw),
    }


def _last(entry: dict) -> dict | None:
    raw = entry.get("last")
    if not isinstance(raw, dict) or raw.get("result") not in ("W", "L", "D"):
        return None
    start = raw.get("start")
    if isinstance(start, bool) or not isinstance(start, (int, float)):
        return None
    return {
        "result": raw["result"],
        "us": raw.get("us") if isinstance(raw.get("us"), str) else "",
        "them": raw.get("them") if isinstance(raw.get("them"), str) else "",
        "opponent": _str(raw.get("opponent")) or "",
        "home": raw.get("home") is True,
        "start": float(start),
        **_opponent(raw),
    }


def _opponent(raw: dict) -> dict:
    """U34: the opponent's mark fields and the two records, all optional
    (a payload from before U34 carries none of them)."""
    return {
        "abbr": _str(raw.get("opponent_abbr")),
        "color": _hex(raw.get("opponent_color")),
        "logo": _str(raw.get("opponent_logo")),
        "opponent_record": _str(raw.get("opponent_record")),
        "record": _str(raw.get("record")),
    }


def _opp_block(view: dict, line_html: str, label: str) -> str:
    """The opponent row: mark beside the `vs`/`at` text and the records.
    Without an abbreviation there is no mark (older payloads), only text."""
    records = " · ".join(
        f"{html.escape(name)} {html.escape(value)}"
        for name, value in ((label, view["record"]), (view["abbr"], view["opponent_record"]))
        if value and name
    )
    rec = f'<div class="sports-rec">{records}</div>' if records else ""
    if view["abbr"] is None:
        return line_html + rec
    return (
        f'<div class="sports-opp"{_team_attrs(view["color"])}>'
        f'{_mark(view["abbr"], view["logo"])}'
        f'<div class="sports-opp-text">{line_html}{rec}</div></div>'
    )


def _card(teams: list[dict], layout: str) -> str:
    chosen = min(teams, key=lambda t: ((1, 0.0) if _next(t) is None else (0, _next(t)["start"])))
    if _next(chosen) is None and _last(chosen) is None:
        return _empty("No games scheduled")
    if layout == "half":
        return _card_half(teams)
    return _card_full(teams, chosen)


def _vs_at(home: bool, opponent: str) -> str:
    return f'{"vs" if home else "at"} {html.escape(opponent)}'


def _card_full(teams: list[dict], chosen: dict) -> str:
    last, nxt = _last(chosen), _next(chosen)
    label = _str(chosen.get("label")) or "Team"
    left = ""
    if last is not None:
        left = (
            '<div class="sports-block sports-last">'
            '<div class="sports-kicker">Last</div>'
            f'<div class="sports-big">{html.escape(last["result"])} '
            f'{html.escape(last["us"])}–{html.escape(last["them"])}</div>'
            + _opp_block(last, f'<div class="sports-line">{_vs_at(last["home"], last["opponent"])}</div>',
                         label)
            + f'<div class="sports-meta">{html.escape(_local_date(last["start"]))}</div>'
            "</div>"
        )
    right = ""
    if nxt is not None:
        right = (
            '<div class="sports-block sports-next">'
            '<div class="sports-kicker">Next</div>'
            f'<div class="sports-big">{html.escape(_local_date(nxt["start"]))}</div>'
            + _opp_block(nxt, f'<div class="sports-line">{_vs_at(nxt["home"], nxt["opponent"])}</div>',
                         label)
            + f'<div class="sports-meta">{_next_meta_time(nxt)}</div>'
            "</div>"
        )
    third = ""
    for entry in teams:
        if entry is chosen:
            continue
        other = _next(entry)
        if other is None:
            continue
        label = _str(entry.get("label")) or "Team"
        third = (
            f'<div class="sports-third">{html.escape(label)} next · '
            f'{html.escape(_local_date(other["start"]))} '
            f'{_vs_at(other["home"], other["opponent"])}</div>'
        )
        break
    return f'<div class="sports-off">{left}{right}{third}{_FIT_NEXT}</div>'


def _next_meta_time(nxt: dict) -> str:
    parts = [_local_time(nxt["start"])]
    if nxt["venue"]:
        parts.append(html.escape(nxt["venue"]))
    if nxt["preseason"]:
        parts.append("preseason")
    return " · ".join(parts)


def _card_half(teams: list[dict]) -> str:
    blocks = []
    for entry in teams:
        nxt = _next(entry)
        if nxt is None:
            continue
        label = _str(entry.get("label")) or "Team"
        meta = " · ".join(
            [_vs_at(nxt["home"], nxt["opponent"]), _local_time(nxt["start"])]
            + ([html.escape(nxt["venue"])] if nxt["venue"] else [])
            + (["preseason"] if nxt["preseason"] else [])
        )
        blocks.append(
            '<div class="sports-block">'
            f'<div class="sports-kicker">{html.escape(label)} · Next</div>'
            f'<div class="sports-big">{html.escape(_local_date(nxt["start"]))}</div>'
            + _opp_block(nxt, f'<div class="sports-meta">{meta}</div>', label)
            + "</div>"
        )
    if not blocks:
        return _empty("No games scheduled")
    return f'<div class="sports-off">{"".join(blocks)}{_FIT_NEXT}</div>'


def _local_time(epoch: float) -> str:
    local = time.localtime(epoch)
    hour12 = local.tm_hour % 12 or 12
    return f"{hour12}:{local.tm_min:02d} {'AM' if local.tm_hour < 12 else 'PM'}"


def _local_date(epoch: float) -> str:
    local = time.localtime(epoch)
    return f"{_WEEKDAYS[local.tm_wday]} {local.tm_mon}/{local.tm_mday}"
