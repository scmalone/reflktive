"""Selectable Weather designs use live source data, never reference values."""
from datetime import datetime, timezone
import pytest
from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widget_specs import default_settings, validate_setting
from studio.widgets.weather import render_weather

TEMPLATES = ('Default', 'Alpine light', 'Rainlight architecture', 'Contour atlas', 'Nocturne coast', 'Ink garden')
DATA = dict(temperature=41.2, condition='snow', is_day=False, place='<Test Harbor>',
            timezone='Pacific/Honolulu', feels_like=38, humidity_pct=82, uv_index=0, wind_mph=11,
            forecast=[dict(date=f'2026-10-{day}', condition='rain', high=50+day, low=30+day) for day in range(21,26)])

def render(template='Default', data=None, state='active', expired=False, **settings):
    return render_weather(Region(widget='weather', settings={'template':template, **settings}),
        RenderContext(now=datetime(2026,10,22,2,tzinfo=timezone.utc).timestamp(),
            sources={'weather':SourceSnapshot('weather',state, DATA if data is None else data,
                                              updated_at=1792600000, expired=expired)}))

@pytest.mark.parametrize('template',TEMPLATES)
def test_templates_render_supplied_readings_and_five_local_dates(template):
    result=render(template)
    assert f'data-template="{template}"' in result
    assert '41.2' in result and '&lt;Test Harbor&gt;' in result
    assert 'Wednesday, October 21' in result and '04:00 PM' in result
    assert result.count('class="cell"')==5
    assert 'Feels like 38°' in result and 'Humidity 82%' in result
    assert '72.4' not in result and 'Austin' not in result
    assert 'data-night="true"' in result

@pytest.mark.parametrize('template',TEMPLATES)
def test_optional_missing_and_degraded_data_are_truthful(template):
    result=render(template,dict(temperature=0,condition='clear',forecast=DATA['forecast'][:2]))
    assert result.count('class="cell"')==2
    assert 'Forecast incomplete' in result and 'Local time unavailable' in result
    assert 'Feels like' not in result and 'Humidity' not in result and 'UV ' not in result
    assert 'Stale' in render(template,expired=True)
    assert 'Last known' in render(template,state='error')
    empty=render(template,{},state='unavailable')
    assert 'Weather unavailable' in empty and 'class="cell"' not in empty


def test_invalid_forecast_entries_are_omitted_and_values_escaped():
    data=DATA | {'forecast':[{}, DATA['forecast'][2],DATA['forecast'][0],DATA['forecast'][0],
                             dict(date='bad',high=2,low=1,condition='rain')]}
    result=render(data=data)
    assert result.count('class="cell"')==2
    assert result.index('data-date="2026-10-21"') < result.index('data-date="2026-10-23"')
    assert '<Test Harbor>' not in result


def test_selection_validation_migration_and_pause():
    assert default_settings('weather')['template']=='Default'
    for value in TEMPLATES: assert validate_setting('weather','template',value)==value
    with pytest.raises(ValueError): validate_setting('weather','template','../../secret')
    assert 'data-motion="Paused"' in render(animation='Paused')
    assert 'wind ' not in render(showWind=False).lower()


def test_pause_records_a_private_phase_anchor_that_survives_edits_and_reload():
    from unittest.mock import patch
    from studio.ops import apply_op
    from studio.scene import Scene

    scene = Scene.from_dict({'layout':'full','regions':[{'widget':'weather'}]})
    op = {'type':'setWidgetSetting','region':0,'key':'animation','value':'Paused'}
    with patch('time.time', return_value=1792607400.456):
        paused = apply_op(scene, op)
    anchor = paused.regions[0].settings['_weather_motion_epoch']
    assert anchor == 1792607400.456
    reloaded = Scene.from_dict(paused.to_dict())
    edited = apply_op(reloaded, op | {'key':'label','value':'Outside'})
    assert edited.regions[0].settings['_weather_motion_epoch'] == anchor
    assert apply_op(edited,op).regions[0].settings['_weather_motion_epoch'] == anchor
    resumed = apply_op(edited,op | {'value':'Animated'})
    assert '_weather_motion_epoch' not in resumed.regions[0].settings
    with pytest.raises(ValueError):
        validate_setting('weather','_weather_motion_epoch',anchor)
    result = render(animation='Paused', _weather_motion_epoch=anchor)
    assert 'data-motion-epoch="1792607400.456"' in result


@pytest.mark.parametrize('template',TEMPLATES)
def test_wind_matches_selected_template_capitalization(template):
    assert 'Wind 11 mph' in render(template)


def test_resume_continues_from_frozen_phase_through_multiple_pause_cycles():
    from unittest.mock import patch
    from studio.ops import apply_op
    from studio.scene import Scene

    scene = Scene.from_dict({'layout':'full','regions':[{'widget':'weather'}]})
    op = {'type':'setWidgetSetting','region':0,'key':'animation','value':'Paused'}
    with patch('time.time',return_value=1000.25):
        paused = apply_op(scene,op)
    with patch('time.time',return_value=1010.25):
        resumed = apply_op(paused,op|{'value':'Animated'})
    assert resumed.regions[0].settings['_weather_motion_offset'] == 10
    reloaded = Scene.from_dict(resumed.to_dict())
    assert reloaded.regions[0].settings['_weather_motion_offset'] == 10
    with patch('time.time',return_value=1020.25):
        paused_again = apply_op(reloaded,op)
    assert paused_again.regions[0].settings['_weather_motion_epoch'] == 1010.25
    with patch('time.time',return_value=1050.25):
        resumed_again = apply_op(paused_again,op|{'value':'Animated'})
    assert resumed_again.regions[0].settings['_weather_motion_offset'] == 40
    context=RenderContext(now=1050.25,sources={'weather':SourceSnapshot('weather','active',DATA)})
    assert 'data-motion-offset="40.0"' in render_weather(resumed_again.regions[0],context)


@pytest.mark.parametrize('template', TEMPLATES)
def test_open_meteo_data_carries_provider_and_license_links_next_to_readings(template):
    result = render(template, DATA | {'provider': 'open-meteo'})
    assert 'href="https://open-meteo.com/"' in result
    assert 'href="https://creativecommons.org/licenses/by/4.0/"' in result
    assert 'Open-Meteo' not in render(template, DATA)
