"""U32: `Cache-Control: no-cache` on /static and the News `longTitles` setting.

Stories are synthetic and `now` is fixed, so paging is exact.
"""
import re

import pytest
from fastapi.testclient import TestClient

from studio.server import create_app
from studio.store import SceneStore
from studio.tests.test_news_widget import eight, render
from studio.widget_specs import WIDGET_SPECS, validate_setting


def make_client(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    return TestClient(create_app(store, render_hook=lambda: b"fake-png"), base_url="http://127.0.0.1")


# --- cache header ---


@pytest.mark.parametrize("path", ["/static/editor/shared.js", "/static/widgets.css"])
def test_static_files_revalidate_and_keep_etag(tmp_path, path):
    client = make_client(tmp_path)
    first = client.get(path)
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-cache"
    etag = first.headers["etag"]
    second = client.get(path, headers={"If-None-Match": etag})
    assert second.status_code == 304
    assert second.headers["cache-control"] == "no-cache"


def test_static_directory_and_missing_file_are_404(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/static/").status_code == 404
    assert client.get("/static/nope.js").status_code == 404


def test_static_star_if_none_match_is_a_304(tmp_path):
    client = make_client(tmp_path)
    resp = client.get("/static/editor/shared.js", headers={"If-None-Match": "*"})
    assert resp.status_code == 304
    assert resp.headers["cache-control"] == "no-cache"


def test_other_routes_do_not_gain_the_header(tmp_path, monkeypatch):
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.jpeg").write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16 + b"\xff\xd9")
    monkeypatch.setattr("studio.asset_routes.SAMPLE_PHOTOS_DIR", photos)
    client = make_client(tmp_path)
    assert "cache-control" not in client.get("/sample-photos/a.jpeg").headers
    assert "cache-control" not in client.get("/").headers
    assert "cache-control" not in client.get("/render").headers


# --- spec ---


def test_long_titles_field_sits_after_show_ages():
    spec = WIDGET_SPECS["news"]
    keys = [f.key for f in spec.settings]
    assert keys.index("longTitles") == keys.index("showAges") + 1
    field = next(f for f in spec.settings if f.key == "longTitles")
    assert (field.label, field.type, field.default) == ("Long titles", "choice", "clamp")
    assert field.choices == ("clamp", "all")


def test_long_titles_validation():
    assert validate_setting("news", "longTitles", "all") == "all"
    with pytest.raises(ValueError):
        validate_setting("news", "longTitles", "sideways")


# --- markup ---


@pytest.mark.parametrize("look", ["focus", "rows", "roll"])
def test_data_long_attribute(look):
    assert 'data-layout="full" data-long="clamp">' in render(look=look)
    assert 'data-long="all">' in render(look=look, longTitles="all")
    assert 'data-long="clamp">' in render(look=look, longTitles="bogus")


@pytest.mark.parametrize("look", ["focus", "rows", "roll"])
def test_clamp_markup_is_unchanged_apart_from_the_attribute(look):
    clamp = render(look=look)
    assert re.sub(r' data-long="clamp"', "", clamp, count=1).count("data-long") == 0
    assert render(look=look, longTitles="bogus") == clamp


# --- rows paging in `all` ---


def titles(html):
    return re.findall(r'<span class="news-row-title">([^<]*)</span>', html)


NAMES = [s["title"] for s in eight()]


def test_clamp_rows_still_show_five_and_four():
    assert len(titles(render(look="rows"))) == 5
    assert len(titles(render(look="rows", width_percent=50))) == 4


def test_all_rows_full_pages_of_three():
    pages = [titles(render(look="rows", longTitles="all", now=15.0 * n)) for n in range(4)]
    assert pages == [NAMES[0:3], NAMES[3:6], NAMES[6:8], NAMES[0:3]]


def test_all_rows_half_pages_of_two():
    pages = [
        titles(render(look="rows", longTitles="all", width_percent=50, now=15.0 * n))
        for n in range(5)
    ]
    assert pages == [NAMES[0:2], NAMES[2:4], NAMES[4:6], NAMES[6:8], NAMES[0:2]]


def test_all_rows_rotate_on_rotate_seconds():
    a = titles(render(look="rows", longTitles="all", rotateSeconds=30, now=29.0))
    b = titles(render(look="rows", longTitles="all", rotateSeconds=30, now=30.0))
    assert a == NAMES[0:3] and b == NAMES[3:6]


def test_all_rows_fewer_stories_than_a_page():
    from studio.tests.test_news_widget import story

    html = render([story("Only", 60)], look="rows", longTitles="all", now=45.0)
    assert titles(html) == ["Only"]
