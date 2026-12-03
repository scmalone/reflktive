"""Austin scenery is a bounded presentation choice, independent of source facts."""
from pathlib import Path

import pytest

from studio.scene import Region, Scene
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widget_specs import validate_setting, default_settings
from studio.widgets.weather import render_weather
from studio.widgets.weather_templates import austin_scenery
from studio.weather_symbols import SCENES

STYLES = ('Austin skyline', 'Austin Capitol')
CHOICES = {'Sunny':'sunny', 'Partly cloudy':'partly-cloudy', 'Cloudy':'cloudy',
           'Raining':'rain', 'Thunderstorms':'thunderstorm', 'Windy':'windy'}
DATA = dict(temperature=63, condition='rain', is_day=True, place='Live Harbor',
            timezone='America/Chicago', wind_mph=12, observed_at=1793114100,
            forecast=[dict(date=f'2026-10-{d}', condition='clear', high=80, low=60) for d in range(27,32)])

def render(style, scenery='Automatic', condition='rain', night=False, width=100):
    data = DATA | {'condition':condition,'is_day':not night}
    region = Region(widget='weather', settings={'template':style, 'scenery':scenery})
    return render_weather(region, RenderContext(now=1793114100,
        sources={'weather':SourceSnapshot('weather','active',data)}), width_percent=width)

@pytest.mark.parametrize('condition,expected', [
    ('clear','sunny'),('mostly-clear','sunny'),('hot','sunny'),
    ('partly-cloudy','partly-cloudy'),('mostly-cloudy','cloudy'),('overcast','cloudy'),
    ('drizzle','rain'),('rain','rain'),('heavy-rain','rain'),('showers','rain'),
    ('thunderstorm','thunderstorm'),('thunderstorm-hail','thunderstorm'),
    ('windy','windy'),('snow','cloudy'),('unavailable','cloudy'),('not-real','cloudy')])
def test_automatic_scenery_follows_condition_families(condition,expected):
    assert austin_scenery(condition,'Automatic') == expected

@pytest.mark.parametrize('style',STYLES)
@pytest.mark.parametrize('scenery,slug',CHOICES.items())
@pytest.mark.parametrize('width',[100,50])
def test_each_manual_image_is_selectable_but_never_changes_live_facts(style,scenery,slug,width):
    html=render(style,scenery,width=width)
    prefix='skyline' if style==STYLES[0] else 'capitol'
    assert f'/static/weather-templates/austin/{prefix}-{slug}.png' in html
    assert 'Live Harbor' in html and '63' in html and '>Rain<' in html
    assert f'data-scenery="{slug}"' in html
    assert 'data-night="false"' in html

@pytest.mark.parametrize('style',STYLES)
@pytest.mark.parametrize('condition',SCENES)
def test_all_source_conditions_have_a_bundled_asset_and_keep_night_logic(style,condition):
    html=render(style,condition=condition,night=True)
    assert 'data-night="true"' in html
    prefix='skyline' if style==STYLES[0] else 'capitol'
    slug=austin_scenery(condition,'Automatic')
    assert f'{prefix}-{slug}.png' in html
    assert (Path(__file__).parents[1]/'static/weather-templates/austin'/f'{prefix}-{slug}.png').is_file()


def test_schema_defaults_validation_and_saved_scene_round_trip():
    assert default_settings('weather')['scenery']=='Automatic'
    for style in STYLES:
        assert validate_setting('weather','template',style)==style
        for choice in ('Automatic',*CHOICES):
            assert validate_setting('weather','scenery',choice)==choice
            scene=Scene.from_dict({'layout':'full','regions':[{'widget':'weather','settings':{'template':style,'scenery':choice}},None]})
            assert Scene.from_dict(scene.to_dict()).regions[0].settings==scene.regions[0].settings
    with pytest.raises(ValueError): validate_setting('weather','scenery','../../secret')


def test_unknown_direct_override_falls_back_and_existing_templates_ignore_scenery():
    assert austin_scenery('rain','../../secret')=='rain'
    html=render('Alpine light','Thunderstorms')
    assert '/a-background.png' in html and '/austin/' not in html


@pytest.mark.parametrize('style',STYLES)
@pytest.mark.parametrize('scenery,slug',CHOICES.items())
def test_simulated_preview_preserves_selected_scenery_without_changing_fixture_facts(style,scenery,slug):
    from studio.preview_fixtures import build_preview
    source=Region(widget='weather',settings={'template':style,'scenery':scenery})
    preview=build_preview(source,'day',50)
    assert preview.region.settings['scenery']==scenery
    assert preview.context.sources['weather'].data['condition']=='clear'
    html=render_weather(preview.region,preview.context,width_percent=50)
    assert f'data-scenery="{slug}"' in html and '>Sunny<' in html
