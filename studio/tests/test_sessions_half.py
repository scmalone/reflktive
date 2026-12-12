"""U33: sessions widget at half width (work order 2026-09-28-u33)."""
import re
from pathlib import Path

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widgets import widget_html
from studio.widgets.sessions import HALF_ROWS, render_sessions

CSS = (Path(__file__).resolve().parents[1] / "static" / "widgets.css").read_text()


def _ctx(rows):
    return RenderContext(
        now=1000.0,
        sources={
            "sessions": SourceSnapshot(
                source_id="sessions", state="active", data={"rows": rows}, updated_at=998.0
            )
        },
    )


def _row(name, status="working", harness="claude-code"):
    return {"session": f"agent:{name}", "harness": harness, "model": "m",
            "session_name": name, "status": status, "updated_at": 990.0}


def _half(rows, **settings):
    return render_sessions(Region(widget="sessions", settings=settings), _ctx(rows), width_percent=50)


def test_half_layout_attribute_and_full_layout_attribute():
    assert 'data-layout="half"' in _half([])
    assert 'data-layout="full"' in render_sessions(Region(widget="sessions"), _ctx([]))
    assert 'data-layout="half"' in render_sessions(Region(widget="sessions"), _ctx([]), width_percent=99)


def test_half_row_is_name_then_status_pill_and_harness():
    html = _half([_row("refactor-auth", "waiting on input", "claude-code")])
    assert (
        '<div class="session-row" data-status="waiting on input">'
        '<span class="session-name">refactor-auth</span>'
        '<span class="session-sub"><span class="session-status">waiting on input</span> · Claude</span></div>'
    ) in html
    assert "session-harness" not in html
    assert html.index("session-name") < html.index("session-sub")


def test_half_sub_line_without_harness_is_status_alone():
    row = _row("x", "done")
    row["harness"] = None
    html = _half([row])
    assert '<span class="session-sub"><span class="session-status">done</span></span>' in html
    assert "·" not in html


def test_half_five_row_cap_and_more_line():
    assert HALF_ROWS == 5
    for total, shown, hidden in ((5, 5, 0), (6, 5, 1), (9, 5, 4)):
        html = _half([_row(f"s{i}") for i in range(total)])
        assert html.count('class="session-row"') == shown
        if hidden:
            assert html.count('<div class="session-more">') == 1
            assert f'<div class="session-more">+{hidden} more</div>' in html
            assert html.index("session-more") > html.rindex('class="session-row"')
        else:
            assert "session-more" not in html


def test_half_max_rows_below_the_cap_applies_and_counts_hidden():
    html = _half([_row(f"s{i}") for i in range(6)], maxRows=3)
    assert html.count('class="session-row"') == 3
    assert '<div class="session-more">+3 more</div>' in html


def test_full_width_has_no_more_line_and_no_cap_of_five():
    rows = [_row(f"s{i}") for i in range(8)]
    html = render_sessions(Region(widget="sessions"), _ctx(rows))
    assert html.count('class="session-row"') == 8
    assert "session-more" not in html and "session-sub" not in html


def test_half_waiting_first_and_ended_class_kept():
    html = _half([_row("a", "ended"), _row("b", "working"), _row("c", "waiting on input")])
    assert html.index(">c<") < html.index(">b<") < html.index(">a<")
    assert '<div class="session-row" data-status="ended">' in html


def test_half_escapes_name_status_and_harness():
    html = _half([{"session": "s", "harness": "<b>h</b>", "session_name": "<script>x</script>",
                   "status": "<i>st</i>", "updated_at": 1.0}])
    assert "<script>" not in html and "<b>" not in html and "<i>" not in html
    assert "&lt;script&gt;x&lt;/script&gt;" in html
    assert "&lt;i&gt;st&lt;/i&gt;" in html and "&lt;b&gt;h&lt;/b&gt;" in html


def test_half_missing_name_keeps_em_dash():
    html = _half([{"session": "s", "status": "working"}])
    assert '<span class="session-name">&mdash;</span>' in html


def test_full_width_markup_is_base_markup_plus_the_attribute():
    html = render_sessions(Region(widget="sessions"), _ctx([_row("one", "done", "codex")]))
    inner = (
        '<div class="w-inner mode-contain sessions-fill" data-layout="full">'
        '<div class="sessions-list">'
        '<div class="session-row" data-status="done">'
        '<span class="session-harness">Codex</span>'
        '<span class="session-name">one</span>'
        '<span class="session-status">done</span></div></div></div>'
    )
    # Observatory frame: the sessions body is unchanged inside it.
    assert html.startswith('<div class="obs-frame">')
    assert f'<div class="obs-body">{inner}</div>' in html


def test_dispatch_forwards_width_percent_to_sessions():
    region = Region(widget="sessions")
    ctx = _ctx([_row("a")])
    assert 'data-layout="half"' in widget_html(region, context=ctx, width_percent=50)
    assert 'data-layout="full"' in widget_html(region, context=ctx)
    assert "session-sub" in widget_html(region, context=ctx, width_percent=50)


def test_half_css_is_scoped_and_never_below_16px():
    rules = re.findall(r'([^{}]*\[data-layout="half"\][^{}]*)\{([^}]*)\}', CSS)
    session_rules = [(s, b) for s, b in rules if ".session-" in s or ".sessions-" in s]
    selectors = " ".join(s for s, _ in session_rules)
    for cls in (".session-name", ".session-sub", ".session-more"):
        assert cls in selectors
    for _, body in session_rules:
        for size in re.findall(r"font-size:\s*(\d+)px", body):
            assert int(size) >= 16
        assert "ellipsis" not in body
        assert "-webkit-line-clamp:none" in body or "line-clamp" not in body
    name = next(b for s, b in session_rules if s.strip().endswith(".session-name"))
    assert "max(16px" in name and "-webkit-line-clamp:none" in name
