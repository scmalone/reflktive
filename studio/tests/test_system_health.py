"""U19 system_health widget: paged metric tiles with threshold colors.

Every test renders through `widget_html` (the dispatch in
`studio/widgets/__init__.py`), so the dispatch branch and the
`width_percent` forwarding are exercised too. The snapshot's
`data["metrics"]` holds one object per metric; data is never trusted, so
the malformed-data cases are covered beside the well-formed ones.
"""
from studio.scene import Canvas, Region, Scene, Split
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widgets import widget_html

EM = "\u2014"

# The gate's FULL payload, reused here as the canonical well-formed snapshot.
FULL_METRICS = {
    "cpu": {"percent": 42.0, "cores": 15},
    "memory": {"percent": 74.3, "used_gb": 23.7, "total_gb": 32.0},
    "battery": {"percent": 65.0, "plugged": False, "minutes_left": 159},
    "disk": {"percent": 26.1, "free_gb": 690.2, "total_gb": 994.7},
    "network": {"down_bps": 1250000.0, "up_bps": 2300.0},
}

# Sentinel: render() builds {"metrics": metrics} unless handed this, which
# produces a snapshot with no metrics key at all.
NO_METRICS_KEY = object()

EMPTY_WAITING = '<div class="sys-empty">Waiting for system stats</div>'
EMPTY_NO_METRICS = '<div class="sys-empty">No metrics to show</div>'


def sys_ctx(data=None, *, now=1000.0, state="active"):
    """A render context whose `system` snapshot holds `data` verbatim (an
    empty context when `data` is None)."""
    sources = {}
    if data is not None:
        sources["system"] = SourceSnapshot(
            source_id="system", state=state, data=data, updated_at=990.0
        )
    return RenderContext(now=now, sources=sources)


def render(payload=FULL_METRICS, *, metrics=None, context="ctx", now=1000.0,
           width_percent=None, history=None, **settings):
    """`payload` is the metrics object in the snapshot; `metrics` is the
    region's metrics setting (the default when None); remaining kwargs are
    further region settings."""
    region = Region(
        widget="system_health",
        settings={**({"metrics": metrics} if metrics is not None else {}), **settings},
    )
    data = {} if payload is NO_METRICS_KEY else {"metrics": payload}
    if history is not None:
        data["history"] = history
    passed = sys_ctx(data, now=now) if context == "ctx" else context
    if width_percent is None:
        return widget_html(region, passed)
    return widget_html(region, passed, width_percent=width_percent)


def tile(metric, level, label, value, context_text, bar=False):
    bar_html = (
        f'<div class="sys-bar"><div class="sys-bar-fill" style="width:{bar}"></div></div>'
        if bar
        else ""
    )
    return (
        f'<div class="sys-tile" data-metric="{metric}" data-level="{level}">'
        f'<div class="sys-label">{label}</div>'
        f'<div class="sys-value">{value}</div>{bar_html}'
        f'<div class="sys-context">{context_text}</div></div>'
    )


# --- structure: one tile per metric, in setting order ---


def test_widget_renders_one_tile_per_metric_in_setting_order():
    html = render()
    assert html.startswith('<div class="obs-frame">')
    assert '<div class="w-inner mode-contain sys-fill">' in html
    order = ["cpu", "memory", "battery", "disk", "network"]
    positions = [html.index(f'data-metric="{m}"') for m in order]
    assert positions == sorted(positions)
    for name in order:
        assert f'data-metric="{name}"' in html


def test_widget_renders_a_page_element_only_when_paging():
    assert '<div class="sys-page">1/2</div>' in render(width_percent=50)
    assert "sys-page" not in render()
    assert "sys-page" not in render(metrics="cpu")


# --- tiles: label, value, context at level ok ---


def test_cpu_tile_renders_percent_and_cores():
    assert tile("cpu", "ok", "CPU", "42%", "15 cores", bar="42%") in render(metrics="cpu")


def test_memory_tile_renders_percent_and_gb_context():
    assert tile(
        "memory", "ok", "MEMORY", "74%", "23.7 of 32.0 GB", bar="74.3%"
    ) in render(metrics="memory")


def test_battery_tile_renders_time_left_when_on_battery():
    assert tile(
        "battery", "ok", "BATTERY", "65%", "2 h 39 min left", bar="65%"
    ) in render(metrics="battery")


def test_battery_contexts_for_charging_short_and_missing_estimates():
    charging = {"percent": 65.0, "plugged": True, "minutes_left": 159}
    html = render({"battery": charging}, metrics="battery")
    assert '<div class="sys-context">charging</div>' in html
    short = {"percent": 65.0, "plugged": False, "minutes_left": 39}
    html = render({"battery": short}, metrics="battery")
    assert '<div class="sys-context">39 min left</div>' in html
    unknown = {"percent": 65.0, "plugged": False}
    html = render({"battery": unknown}, metrics="battery")
    assert '<div class="sys-context">on battery</div>' in html
    negative = {"percent": 65.0, "plugged": False, "minutes_left": None}
    html = render({"battery": negative}, metrics="battery")
    assert '<div class="sys-context">on battery</div>' in html


def test_disk_tile_renders_percent_and_free_gb():
    assert tile("disk", "ok", "DISK", "26%", "690 GB free", bar="26.1%") in render(
        metrics="disk"
    )


def test_network_tile_renders_the_down_rate_and_up_context_without_a_bar():
    html = render(metrics="network")
    assert tile("network", "ok", "NETWORK", "1.3 MB/s", "up 2.3 KB/s") in html
    assert "sys-bar" not in html


def test_rate_formatter_uses_1000_based_units_and_one_decimal_below_ten():
    for bps, text in (
        (950, "950 B/s"),
        (999, "999 B/s"),
        (1000, "1.0 KB/s"),
        (1250000, "1.3 MB/s"),
        (12000000, "12 MB/s"),
        (12000000000, "12 GB/s"),
    ):
        html = render({"network": {"down_bps": bps, "up_bps": 0}}, metrics="network")
        assert f'<div class="sys-value">{text}</div>' in html, bps


# --- metric parsing: strip, unknown, repeats, absent from payload ---


def test_metric_list_is_stripped_and_empty_entries_dropped():
    html = render(metrics="  cpu , memory ,  ")
    assert 'data-metric="cpu"' in html
    assert 'data-metric="memory"' in html
    assert 'data-metric="battery"' not in html


def test_unknown_names_and_repeats_are_dropped_first_wins():
    html = render(metrics="network, bogus, network")
    assert html.count('class="sys-tile"') == 1
    assert 'data-metric="network"' in html
    assert "bogus" not in html


def test_metrics_absent_from_the_payload_are_dropped():
    data = {k: v for k, v in FULL_METRICS.items() if k != "battery"}
    html = render(data)
    assert 'data-metric="battery"' not in html
    assert html.count('class="sys-tile"') == 4


def test_metric_whose_payload_value_is_not_an_object_is_dropped():
    html = render({"cpu": 42, "memory": FULL_METRICS["memory"]}, metrics="cpu, memory")
    assert 'data-metric="cpu"' not in html
    assert 'data-metric="memory"' in html


# --- levels and reason lines ---


def test_cpu_level_warns_then_goes_crit_with_the_reason_line():
    warn = {"percent": 85.0, "cores": 15}
    assert tile("cpu", "warn", "CPU", "85%", "above 85%", bar="85%") in render(
        {"cpu": warn}, metrics="cpu"
    )
    crit = {"percent": 96.4, "cores": 15}
    assert tile("cpu", "crit", "CPU", "96%", "above 95%", bar="96.4%") in render(
        {"cpu": crit}, metrics="cpu"
    )


def test_below_the_warn_threshold_the_level_is_ok():
    ok = {"percent": 84.9, "cores": 15}
    assert tile("cpu", "ok", "CPU", "85%", "15 cores", bar="84.9%") in render(
        {"cpu": ok}, metrics="cpu"
    )


def test_crit_wins_over_warn_when_both_hold():
    html = render(
        {"memory": {"percent": 97.0, "used_gb": 31, "total_gb": 32}}, metrics="memory"
    )
    assert 'data-metric="memory" data-level="crit"' in html
    assert '<div class="sys-context">above 95%</div>' in html


def test_explicit_thresholds_change_the_trip_points():
    html = render(
        {"cpu": {"percent": 60.0, "cores": 4}}, metrics="cpu", cpuWarn=50, cpuCrit=70
    )
    assert 'data-metric="cpu" data-level="warn"' in html
    assert '<div class="sys-context">above 50%</div>' in html


def test_battery_level_is_inverted():
    for percent, level, reason in (
        (21.0, "ok", "on battery"),
        (20.0, "warn", "below 20%"),
        (11.0, "warn", "below 20%"),
        (10.0, "crit", "below 10%"),
        (5.0, "crit", "below 10%"),
    ):
        data = {"percent": percent, "plugged": False}
        html = render({"battery": data}, metrics="battery")
        assert f'data-metric="battery" data-level="{level}"' in html, percent
        assert f'<div class="sys-context">{reason}</div>' in html, percent


def test_disk_uses_its_own_thresholds():
    html = render(
        {"disk": {"percent": 90.0, "free_gb": 1, "total_gb": 10}}, metrics="disk"
    )
    assert 'data-metric="disk" data-level="warn"' in html
    assert '<div class="sys-context">above 90%</div>' in html


def test_network_is_always_ok():
    html = render({"network": {"down_bps": 999999999999, "up_bps": 1}}, metrics="network")
    assert 'data-metric="network" data-level="ok"' in html


def test_the_reason_line_replaces_the_ok_context():
    html = render(
        {"memory": {"percent": 92.0, "used_gb": 29.4, "total_gb": 32.0}},
        metrics="memory",
    )
    assert "of 32.0 GB" not in html
    assert '<div class="sys-context">above 85%</div>' in html


# --- bar clamping ---


def test_bar_width_clamps_to_0_and_100():
    high = {"percent": 140.0, "cores": 15}
    assert 'style="width:100%"' in render({"cpu": high}, metrics="cpu")
    low = {"percent": -5.0, "cores": 15}
    assert 'style="width:0%"' in render({"cpu": low}, metrics="cpu")


# --- paging and grid columns ---


def test_full_width_auto_shows_all_five_tiles_on_one_page():
    html = render()
    assert html.count('class="sys-tile"') == 5
    assert "sys-page" not in html
    assert 'grid-template-columns:repeat(5,1fr)' in html


def test_half_width_auto_pages_after_four_tiles():
    html = render(width_percent=50, now=1000.0)
    assert html.count('class="sys-tile"') == 4
    assert '<div class="sys-page">1/2</div>' in html
    assert 'data-metric="network"' not in html


def test_page_index_moves_with_context_now():
    first = render(width_percent=50, now=1005.0)
    assert '<div class="sys-page">1/2</div>' in first
    second = render(width_percent=50, now=1010.0)
    assert '<div class="sys-page">2/2</div>' in second
    assert second.count('class="sys-tile"') == 1
    assert 'data-metric="network"' in second


def test_page_seconds_zero_pins_the_first_page():
    html = render(width_percent=50, now=1010.0, pageSeconds=0)
    assert '<div class="sys-page">1/2</div>' in html
    assert html.count('class="sys-tile"') == 4


def test_explicit_per_page_caps_the_tiles_per_page():
    html = render(perPage="3", now=1000.0)
    assert html.count('class="sys-tile"') == 3
    assert '<div class="sys-page">1/2</div>' in html
    second = render(perPage="3", now=1010.0)
    assert '<div class="sys-page">2/2</div>' in second
    assert second.count('class="sys-tile"') == 2


def test_grid_columns_follow_the_page_tile_count():
    assert 'grid-template-columns:repeat(5,1fr)' in render()
    assert 'grid-template-columns:repeat(1,1fr)' in render(metrics="network")
    assert 'grid-template-columns:repeat(2,1fr)' in render(width_percent=50)
    half_two = render(
        {k: FULL_METRICS[k] for k in ("cpu", "memory")},
        metrics="cpu, memory", width_percent=50,
    )
    assert 'grid-template-columns:repeat(2,1fr)' in half_two
    half_one = render(width_percent=50, now=1010.0)
    assert 'grid-template-columns:repeat(1,1fr)' in half_one


# --- empty states: visible, never blank ---


def test_no_snapshot_or_no_metrics_object_waits_for_stats():
    html = widget_html(Region(widget="system_health"), None)
    assert EMPTY_WAITING in html
    assert '<span class="obs-meta">Waiting for stats</span>' in html
    for data in (NO_METRICS_KEY, None, "junk"):
        html = render(data)
        assert EMPTY_WAITING in html
        # The snapshot exists but carries no metrics: the meta names the
        # age of that (empty) update rather than claiming it is missing.
        assert '<span class="obs-meta">Updated 10s ago</span>' in html


def test_an_empty_metric_list_says_there_is_nothing_to_show():
    for html in (
        render({}),
        render({k: v for k, v in FULL_METRICS.items() if k != "battery"}, metrics="battery"),
        render(FULL_METRICS, metrics="bogus"),
    ):
        assert EMPTY_NO_METRICS in html
        assert '<span class="obs-meta">Updated 10s ago</span>' in html


# --- escaping and untrusted data ---


def test_payload_text_never_reaches_the_html_as_markup():
    hostile = {
        "cpu": {"percent": 42.0, "cores": "<script>1</script>"},
        "memory": {"percent": 10.0, "used_gb": "<b>1</b>", "total_gb": "x"},
    }
    html = render(hostile, metrics="cpu, memory")
    assert "<script>" not in html
    assert "<b>" not in html
    assert f'<div class="sys-context">{EM} cores</div>' in html
    assert f'<div class="sys-context">{EM} of {EM} GB</div>' in html


def test_metrics_setting_text_is_never_rendered():
    # Drive the renderer with an unsanitized region: the setting only feeds
    # the fixed vocabulary match, so markup in it can never reach the HTML.
    region = Region(widget="system_health")
    object.__setattr__(
        region, "settings", {**region.settings, "metrics": "cpu,<script>"}
    )
    html = widget_html(region, sys_ctx({"metrics": FULL_METRICS}))
    assert "<script>" not in html
    assert 'data-metric="cpu"' in html


# --- width_percent plumbing ---


def test_width_percent_changes_nothing_for_other_kinds():
    # U34: weather and clock now take width_percent (tests/test_fill_the_space.py).
    assert widget_html(Region(widget="push_data"), None, width_percent=50) == widget_html(
        Region(widget="push_data")
    )
    assert widget_html(Region(widget="push_data"), None, width_percent=100) == widget_html(
        Region(widget="push_data")
    )


def test_a_split_scene_renders_each_region_at_its_slot_percent():
    from studio.templates import compose_canvas_html

    scene = Scene(
        canvas=Canvas(),
        split=Split(),
        regions=(
            Region(widget="system_health"),
            Region(
                widget="system_health",
                settings={"metrics": "network", "pageSeconds": 0},
            ),
        ),
        layout="split",
    )
    html = compose_canvas_html(scene, sys_ctx({"metrics": FULL_METRICS}, now=1000.0))
    # Region 0 at 50%: five tiles page four at a time. Region 1 at 50%: one
    # tile fills the half region on a single page.
    assert '<div class="sys-page">1/2</div>' in html
    assert html.count('class="sys-tile"') == 5


# --- styles ---


def _css() -> str:
    from pathlib import Path

    return (
        Path(__file__).resolve().parent.parent / "static" / "widgets.css"
    ).read_text()


def test_widgets_css_styles_every_sys_class():
    css = _css()
    assert ".w-inner.sys-fill{" in css
    for name in (
        "grid", "tile", "label", "value", "bar", "bar-fill", "context", "page", "empty",
    ):
        assert f".sys-{name}{{" in css, name


def test_widgets_css_colors_the_threshold_levels():
    css = _css()
    assert '.sys-tile[data-level="warn"] .sys-value{color:#ffb454}' in css
    assert '.sys-tile[data-level="warn"] .sys-bar-fill{background:#ffb454}' in css
    assert '.sys-tile[data-level="crit"] .sys-value{color:#ff7b72}' in css
    assert '.sys-tile[data-level="crit"] .sys-bar-fill{background:#ff7b72}' in css


def test_widgets_css_scales_tile_text_from_a_size_container():
    css = _css()
    start = css.index(".sys-tile{")
    tile_rule = css[start:css.index("}", start)]
    assert "container-type:size" in tile_rule
    start = css.index(".sys-value{")
    value_rule = css[start:css.index("}", start)]
    assert "cqh" in value_rule and "cqw" in value_rule


def test_widgets_css_wraps_the_context_line_with_a_two_line_backstop():
    css = _css()
    start = css.index(".sys-context{")
    rule = css[start:css.index("}", start)]
    assert "font-size:max(16px,min(18px,13cqh))" in rule
    assert "overflow-wrap:anywhere" in rule and "-webkit-line-clamp:2" in rule
    assert "nowrap" not in rule and "text-overflow" not in rule
    # The lone-tile override keeps the same floor shape.
    assert "font-size:max(16px,min(26px,8cqh))" in css


# --- Observatory sparklines (2026-12-07) ---


def test_history_draws_one_sparkline_per_series_with_two_points():
    html = render(history={"cpu": [10.0, 20.0, 30.0], "memory": [5.0, 5.0, 5.0]})
    assert html.count('class="sys-spark"') == 2
    # 10..30 fills the 0..30 viewBox with a 2 px pad; a flat series sits
    # on the middle line instead of dividing by zero.
    assert '<polyline points="0.0,28.0 50.0,15.0 100.0,2.0"/>' in html
    assert '<polyline points="0.0,15.0 50.0,15.0 100.0,15.0"/>' in html


def test_a_single_point_draws_no_sparkline():
    assert "sys-spark" not in render(history={"cpu": [42.0]})


def test_history_junk_is_ignored():
    html = render(history={"cpu": [1.0, None, "x", 3.0], "bogus": [1.0, 2.0]})
    assert html.count('class="sys-spark"') == 1  # cpu's two usable numbers
    assert 'data-metric="bogus"' not in html


def test_history_must_be_an_object():
    assert "sys-spark" not in render(history=[1, 2, 3])


def test_hiding_network_hides_its_footer_rates():
    html = render(metrics="cpu")
    assert "↓" not in html and "↑" not in html
