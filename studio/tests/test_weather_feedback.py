"""Owner October 27 regressions, entirely synthetic and no-panel."""

from studio.tests.source_preferences import WEATHER_LOCATION, WEATHER_PLACE
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widgets.weather import render_weather
from studio.preview_fixtures import build_preview, KIND_STATES
from studio.sources.weather import OpenMeteoSource

ZONE = ZoneInfo('America/Chicago')
def stamp(hour, minute=0, day=27):
    return datetime(2026, 10, day, hour, minute, tzinfo=ZONE).timestamp()

DATA = dict(temperature=65, condition='clear', is_day=False, timezone='America/Chicago',
            place='Synthetic Harbor', observed_at=stamp(7),
            sun_times=[dict(date='2026-10-27', sunrise=stamp(7,40), sunset=stamp(18,45))],
            forecast=[dict(date=f'2026-10-{d}',condition='clear',high=80,low=60) for d in range(27,32)])

@pytest.mark.parametrize('template', ['Default', 'Alpine light', 'Rainlight architecture', 'Contour atlas', 'Nocturne coast', 'Ink garden'])
@pytest.mark.parametrize('reported_is_day', [False, True])
@pytest.mark.parametrize('hour,minute,night', [(7,39,True),(7,40,False),(9,50,False),(18,44,False),(18,45,True)])
def test_cached_night_report_tracks_local_sunrise_and_sunset(template,hour,minute,night,reported_is_day):
    context=RenderContext(now=stamp(hour,minute),sources={'weather':SourceSnapshot('weather','active',DATA | {'is_day':reported_is_day},updated_at=stamp(7))})
    html=render_weather(Region(widget='weather',settings={'template':template}),context)
    assert f'data-night="{str(night).lower()}"' in html


def test_stale_readings_show_observation_time_separately_from_clock():
    context=RenderContext(now=stamp(9,51),sources={'weather':SourceSnapshot('weather','active',DATA,updated_at=stamp(9,51),expired=True)})
    html=render_weather(Region(widget='weather'),context)
    assert 'Local time' in html
    assert 'Readings as of' in html and '07:00 AM' in html
    assert 'Stale' in html

@pytest.mark.parametrize('state', ['day','night','rain','snow','thunderstorm','stale','error','unavailable','incomplete_forecast'])
def test_weather_has_safe_preview_states(state):
    assert state in KIND_STATES.get('weather',())
    preview=build_preview(Region(widget='weather'),state,100)
    html=render_weather(preview.region,preview.context)
    if state=='day': assert 'data-night="false"' in html
    if state=='night': assert 'data-night="true"' in html
    if state=='stale': assert 'Stale' in html
    if state=='error': assert 'source error' in html
    if state=='unavailable': assert 'Weather unavailable' in html


def test_weather_rechecks_hourly_deadline_in_short_sleeps_after_wake():
    from studio.sources.runner import run_sources
    from studio.sources.registry import SourceRegistry
    async def scenario():
        now=[stamp(7)]
        sleeps=[]
        source=OpenMeteoSource(fetch_json=lambda url: {'current':dict(temperature_2m=65,weather_code=0,wind_speed_10m=0,is_day=0)},clock=lambda:now[0], location=WEATHER_LOCATION, place=WEATHER_PLACE)
        async def sleep(delay):
            sleeps.append(delay)
            raise asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            await run_sources(SourceRegistry(clock=lambda:now[0]),[source],sleep=sleep)
        assert sleeps and sleeps[0]<=30
    asyncio.run(scenario())


def test_provider_solar_times_and_observation_use_location_timezone():
    from studio.sources.weather import _payload_from_report, _forecast_url
    report=dict(timezone='America/Chicago',
                current=dict(time='2026-10-27T07:00',temperature_2m=65,weather_code=0,wind_speed_10m=0,is_day=0),
                daily=dict(time=['2026-10-27','2026-10-28'],sunrise=['2026-10-27T07:40',None],sunset=['2026-10-27T18:45','bad']))
    payload=_payload_from_report(report)
    assert payload['observed_at']==stamp(7)
    assert payload['sun_times']==DATA['sun_times']
    assert ',sunrise,sunset&' in _forecast_url('30,-97')


def test_weather_polls_after_sleep_jump_without_extra_hourly_fetches():
    from studio.sources.runner import run_sources
    from studio.sources.registry import SourceRegistry
    async def scenario():
        now=[stamp(7)]
        fetches=[]
        def fetch(url):
            fetches.append(now[0])
            return {'current':dict(temperature_2m=65,weather_code=0,wind_speed_10m=0,is_day=0)}
        source=OpenMeteoSource(fetch_json=fetch,clock=lambda:now[0], location=WEATHER_LOCATION, place=WEATHER_PLACE)
        sleeps=[]
        async def sleep(delay):
            sleeps.append(delay)
            if len(sleeps)==1:
                now[0]+=3*3600  # machine slept while a monotonic sleep was pending
            else:
                raise asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            await run_sources(SourceRegistry(clock=lambda:now[0]),[source],sleep=sleep)
        assert fetches==[stamp(7),stamp(10)]
        assert max(sleeps)<=30
    asyncio.run(scenario())


def test_short_wake_checks_do_not_fetch_more_often_than_hourly():
    from studio.sources.runner import run_sources
    from studio.sources.registry import SourceRegistry
    async def scenario():
        now=[stamp(7)]; fetches=[]
        def fetch(url):
            fetches.append(now[0])
            return {'current':dict(temperature_2m=65,weather_code=0,wind_speed_10m=0,is_day=0)}
        source=OpenMeteoSource(fetch_json=fetch,clock=lambda:now[0], location=WEATHER_LOCATION, place=WEATHER_PLACE)
        async def sleep(delay):
            if now[0]>=stamp(8): raise asyncio.CancelledError
            now[0]+=delay
        with pytest.raises(asyncio.CancelledError):
            await run_sources(SourceRegistry(clock=lambda:now[0]),[source],sleep=sleep)
        assert fetches==[stamp(7),stamp(8)]
    asyncio.run(scenario())


@pytest.mark.parametrize('age,stale', [(60,False),(7200,False),(7201,True)])
def test_reading_freshness_uses_observation_not_event_receipt(age,stale):
    now=stamp(9,51)
    data=DATA | {'observed_at':now-age}
    context=RenderContext(now=now,sources={'weather':SourceSnapshot('weather','active',data,updated_at=now)})
    html=render_weather(Region(widget='weather'),context)
    assert ('Stale · last known readings' in html)==stale


def test_malformed_or_outdated_solar_schedule_preserves_provider_flag():
    from studio.widgets.weather_templates import is_day_at
    for schedule in (None, [], [{}], [{'date':'wrong','sunrise':0,'sunset':1}], [{'date':'2026-10-27','sunrise':float('nan'),'sunset':stamp(18)}]):
        assert is_day_at(DATA | {'sun_times':schedule,'is_day':True},stamp(9))
        assert not is_day_at(DATA | {'sun_times':schedule,'is_day':False},stamp(9))
