"""U17 push_data widget: titled key/value rows from one pushed dataset.

Every test renders through `widget_html` (the dispatch in
`studio/widgets/__init__.py`), so the dispatch branch is exercised too. A
region binds `push:<dataset>` through its `dataset` setting; the snapshot's
`data["fields"]` becomes the rows.
"""
from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widgets import widget_html

EM_DASH = "\u2014"


def push_ctx(data=None, *, dataset="main", state="active", error=None):
    """A render context holding one pushed dataset, `push:<dataset>`."""
    source_id = f"push:{dataset}"
    snapshot = SourceSnapshot(
        source_id=source_id,
        state=state,
        data=dict(data or {}),
        updated_at=990.0,
        last_kind="error" if error else "update",
        error=error,
    )
    return RenderContext(now=1000.0, sources={source_id: snapshot})


def render(data=None, *, dataset="main", error=None, **settings):
    region = Region(widget="push_data", settings={"dataset": dataset, **settings})
    return widget_html(region, push_ctx(data, dataset=dataset, error=error))


def row(key, value):
    return (
        f'<div class="push-row"><span class="push-key">{key}</span>'
        f'<span class="push-value">{value}</span></div>'
    )


# --- structure and title ---


def test_widget_fills_the_region_with_a_title_and_rows():
    html = render({"title": "Build", "fields": {"status": "green"}})
    assert html.startswith('<div class="w-inner mode-contain push-fill">')
    assert '<div class="push-title">Build</div>' in html
    assert f'<div class="push-rows">{row("status", "green")}</div>' in html


def test_title_setting_wins_over_the_pushed_title():
    html = render({"title": "Pushed", "fields": {"a": 1}}, title="Mine")
    assert '<div class="push-title">Mine</div>' in html
    assert "Pushed" not in html


def test_pushed_title_is_used_when_the_setting_is_empty():
    html = render({"title": "Pushed", "fields": {"a": 1}})
    assert '<div class="push-title">Pushed</div>' in html


def test_dataset_name_is_the_title_without_a_setting_or_a_pushed_title():
    assert '<div class="push-title">extra</div>' in render({"fields": {"a": 1}}, dataset="extra")
    # A cleared ("title": null) or non-string pushed title counts as absent.
    assert '<div class="push-title">extra</div>' in render(
        {"title": None, "fields": {"a": 1}}, dataset="extra"
    )
    assert '<div class="push-title">extra</div>' in render(
        {"title": 42, "fields": {"a": 1}}, dataset="extra"
    )
    assert '<div class="push-title">extra</div>' in render(
        {"title": "", "fields": {"a": 1}}, dataset="extra"
    )


def test_widget_reads_only_its_own_dataset():
    region = Region(widget="push_data", settings={"dataset": "extra"})
    context = RenderContext(
        now=1000.0,
        sources={
            "push:main": SourceSnapshot("push:main", "active", {"fields": {"wrong": 1}}, 990.0),
            "push:extra": SourceSnapshot("push:extra", "active", {"fields": {"right": 2}}, 990.0),
        },
    )
    html = widget_html(region, context)
    assert row("right", "2") in html
    assert "wrong" not in html


# --- rows: order, keys, maxRows ---


def test_all_keys_render_sorted_when_keys_is_empty():
    html = render({"fields": {"nested": 0, "beta": 0, "alpha": 0, "flag": 0}})
    assert html.index(">alpha<") < html.index(">beta<") < html.index(">flag<") < html.index(">nested<")


def test_keys_setting_picks_and_orders_rows_and_strips_whitespace():
    html = render({"fields": {"a": "A", "b": "B", "c": "C"}}, keys=" b , a,, missing ,")
    assert (
        f'<div class="push-rows">{row("b", "B")}{row("a", "A")}{row("missing", EM_DASH)}</div>'
    ) in html
    assert ">c<" not in html


def test_max_rows_caps_the_rows_and_adds_a_more_line():
    fields = {f"k{i:02d}": i for i in range(10)}
    html = render({"fields": fields}, maxRows=3)
    assert html.count('class="push-row"') == 3
    assert row("k00", "0") in html and row("k02", "2") in html
    assert "k03" not in html
    assert '<div class="push-more">+7 more</div>' in html


def test_no_more_line_when_every_row_fits():
    html = render({"fields": {"a": 1, "b": 2}}, maxRows=2)
    assert html.count('class="push-row"') == 2
    assert "push-more" not in html


def test_default_max_rows_is_six():
    html = render({"fields": {f"k{i}": i for i in range(8)}})
    assert html.count('class="push-row"') == 6
    assert '<div class="push-more">+2 more</div>' in html


def test_max_rows_counts_listed_keys_including_absent_ones():
    html = render({"fields": {"other": 1}}, keys="x, y, z", maxRows=2)
    assert html.count('class="push-row"') == 2
    assert '<div class="push-more">+1 more</div>' in html


# --- values ---


def test_values_render_booleans_numbers_none_strings_and_compact_json():
    html = render(
        {
            "fields": {
                "flag": True,
                "off": False,
                "count": 3,
                "ratio": 0.5,
                "none": None,
                "text": "two",
                "nested": {"x": [1, 2]},
                "list": ["caf\u00e9", 1],
            }
        },
        maxRows=12,
    )
    assert row("flag", "true") in html
    assert row("off", "false") in html
    assert row("count", "3") in html
    assert row("ratio", "0.5") in html
    assert row("none", EM_DASH) in html
    assert row("text", "two") in html
    assert row("nested", '{&quot;x&quot;:[1,2]}') in html
    # ensure_ascii=False: non-ASCII stays readable, not a \u00e9 escape.
    assert row("list", '[&quot;caf\u00e9&quot;,1]') in html


def test_labels_and_values_truncate_at_the_500_character_ceiling():
    key = "k" * 501
    value = "v" * 501
    html = render({"fields": {key: value, "short": "fits"}})
    assert row("k" * 499 + "\u2026", "v" * 499 + "\u2026") in html
    assert row("short", "fits") in html


def test_exact_limit_lengths_are_not_truncated():
    key = "k" * 500
    value = "v" * 500
    assert row(key, value) in render({"fields": {key: value}})


def test_value_over_the_old_60_character_cap_renders_whole():
    # U29: the cap is a payload sanity ceiling, not display fitting; a 61
    # character value used to be clipped to 60 + an ellipsis.
    assert row("k", "v" * 61) in render({"fields": {"k": "v" * 61}})


# --- escaping ---


def test_markup_in_keys_values_and_pushed_title_renders_as_text():
    # Short enough to stay under the 24-character label limit.
    script = "<script>1</script>"
    html = render({"title": script, "fields": {script: script}})
    assert "<script>" not in html
    escaped = "&lt;script&gt;1&lt;/script&gt;"
    assert f'<div class="push-title">{escaped}</div>' in html
    assert f'<span class="push-key">{escaped}</span>' in html
    assert f'<span class="push-value">{escaped}</span>' in html


def test_markup_in_the_title_setting_is_escaped():
    html = render({"fields": {"a": 1}}, title="<b>x</b>")
    assert "<b>" not in html
    assert '<div class="push-title">&lt;b&gt;x&lt;/b&gt;</div>' in html


def test_markup_in_the_error_message_is_escaped():
    html = render({"fields": {"a": 1}}, error="<script>alert(1)</script>")
    assert "<script>" not in html
    assert '<div class="push-error">&lt;script&gt;alert(1)&lt;/script&gt;</div>' in html


def test_dataset_name_is_escaped_where_it_is_rendered():
    # Region sanitizing keeps markup out of `dataset` (the pattern), so this
    # drives the renderer with an unsanitized region to prove the escape.
    region = Region(widget="push_data")
    object.__setattr__(region, "settings", {**region.settings, "dataset": "<i>x"})
    html = widget_html(region, RenderContext(now=1000.0, sources={}))
    assert "<i>" not in html
    assert "&lt;i&gt;x" in html


# --- error line ---


def test_error_line_sits_under_the_rows_and_keeps_the_data():
    html = render({"fields": {"a": 1}}, error="sensor offline")
    assert row("a", "1") in html
    assert html.index('class="push-rows"') < html.index('<div class="push-error">sensor offline</div>')


def test_error_line_truncates_to_80_characters():
    html = render({"fields": {"a": 1}}, error="e" * 100)
    assert '<div class="push-error">' + "e" * 79 + "\u2026</div>" in html


def test_no_error_line_without_an_error():
    html = render({"fields": {"a": 1}})
    # The row check keeps this from passing vacuously on non-push output.
    assert row("a", "1") in html
    assert "push-error" not in html


def test_error_on_a_dataset_that_never_had_fields_still_shows_the_message():
    html = render({}, error="boom")
    assert "push:main has no fields object" in html
    assert '<div class="push-error">boom</div>' in html


# --- empty states: visible, never blank ---


def test_no_snapshot_names_the_dataset_and_how_to_push():
    region = Region(widget="push_data", settings={"dataset": "extra"})
    for context in (None, RenderContext(now=1000.0, sources={})):
        html = widget_html(region, context)
        assert '<div class="push-title">extra</div>' in html
        assert '<div class="push-empty">No data pushed to push:extra</div>' in html
        assert '<div class="push-empty">POST /events (see HANDOFF.md)</div>' in html
        assert "push-row" not in html


def test_missing_or_non_object_fields_says_so():
    for data in ({"title": "T"}, {"fields": [1, 2]}, {"fields": "text"}, {"fields": None}):
        html = render(data)
        assert '<div class="push-empty">push:main has no fields object</div>' in html
        assert "push-row" not in html


def test_empty_fields_object_says_so():
    html = render({"fields": {}})
    assert '<div class="push-empty">No fields in push:main</div>' in html
    assert "push-row" not in html


def test_empty_state_keeps_the_pushed_title():
    html = render({"title": "Main", "fields": {}})
    assert '<div class="push-title">Main</div>' in html


# --- styles ---


def _css_rule(css, selector):
    start = css.index(selector + "{")
    return css[start: css.index("}", start)]


def test_widgets_css_styles_every_push_class():
    from pathlib import Path

    css = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()
    assert ".w-inner.push-fill{" in css
    for name in ("title", "rows", "row", "key", "value", "more", "error", "empty"):
        assert f".push-{name}{{" in css, name


def test_widgets_css_wraps_and_shrinks_key_and_value_text():
    from pathlib import Path

    css = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()
    row_rule = _css_rule(css, ".push-row")
    assert "container-type:size" in row_rule
    assert "overflow:hidden" in row_rule
    assert "white-space:nowrap" not in row_rule
    for selector, size in ((".push-key", "max(16px,min(22px,50cqh))"), (".push-value", "max(16px,min(48px,65cqh))")):
        rule = _css_rule(css, selector)
        assert f"font-size:{size}" in rule, selector
        assert "overflow-wrap:anywhere" in rule, selector
        assert "-webkit-line-clamp:2" in rule, selector
        assert "white-space:nowrap" not in rule, selector
        assert "text-overflow" not in rule, selector


def test_widgets_css_keeps_short_fixed_push_lines_single_line():
    from pathlib import Path

    css = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()
    for selector in (".push-title", ".push-error", ".push-empty"):
        rule = _css_rule(css, selector)
        assert "overflow:hidden" in rule, selector
        assert "white-space:nowrap" in rule, selector
        assert "text-overflow:ellipsis" in rule, selector
