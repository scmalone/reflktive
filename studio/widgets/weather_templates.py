"""Weather-only presentation shared by the editor, thumbnails and live canvas."""
from datetime import date, datetime
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import math
import re

from studio.weather_icons import icon_svg
from studio.weather_symbols import SCENES, condition_label

BACKDROPS = {'Alpine light':'a', 'Rainlight architecture':'b', 'Contour atlas':'c',
             'Nocturne coast':'d', 'Ink garden':'e',
             'Austin skyline':'austin-skyline', 'Austin Capitol':'austin-capitol'}


AUSTIN_SCENERY = {'Sunny':'sunny', 'Partly cloudy':'partly-cloudy', 'Cloudy':'cloudy',
                 'Raining':'rain', 'Thunderstorms':'thunderstorm', 'Windy':'windy'}

_CHICAGO_PLACES = {
    'chicago',
    'chicago, illinois',
    'chicago, il',
    'chicago, illinois, united states',
    'chicago, il, united states',
    'chicago, illinois, us',
    'chicago, il, us',
    'chicago, illinois, usa',
    'chicago, il, usa',
}


def _is_chicago(place: object) -> bool:
    """Match the geocoder label and common manually entered equivalents."""
    if not isinstance(place, str):
        return False
    return ', '.join(part.strip() for part in place.casefold().split(',')) in _CHICAGO_PLACES


def austin_scenery(condition, selection='Automatic'):
    """Manual scenery never changes live facts; unknown conditions lean cloudy."""
    if selection in AUSTIN_SCENERY:
        return AUSTIN_SCENERY[selection]
    return {'clear':'sunny', 'mostly-clear':'sunny', 'hot':'sunny',
            'partly-cloudy':'partly-cloudy', 'windy':'windy',
            'drizzle':'rain', 'rain':'rain', 'heavy-rain':'rain', 'showers':'rain',
            'thunderstorm':'thunderstorm', 'thunderstorm-hail':'thunderstorm'}.get(condition, 'cloudy')


_STORM_BANK = '<svg class="storm-bank weather-motion" viewBox="0 0 1280 480" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="bank" x2="0" y2="1"><stop stop-color="#17202c"/><stop offset=".7" stop-color="#475462"/><stop offset="1" stop-color="#7e8890" stop-opacity=".2"/></linearGradient><filter id="rough"><feTurbulence type="fractalNoise" baseFrequency=".009 .018" numOctaves="3" seed="17" result="noise"/><feDisplacementMap in="SourceGraphic" in2="noise" scale="38"/></filter></defs><g fill="url(#bank)" filter="url(#rough)"><ellipse cx="100" cy="45" rx="340" ry="215"/><ellipse cx="430" cy="5" rx="360" ry="240"/><ellipse cx="800" cy="30" rx="350" ry="195"/><ellipse cx="1170" cy="40" rx="350" ry="230"/></g></svg>'
_STORM_SCRIPT = "<script>(()=>{const root=document.currentScript.parentElement;const flash=root.querySelector('.storm-flash');if(!flash)return;let remaining=10000+Math.random()*20000;let last=performance.now();const timer=setInterval(()=>{if(!root.isConnected){clearInterval(timer);return;}const now=performance.now(),dt=now-last;last=now;if(root.dataset.motion==='Paused')return;remaining-=dt;if(remaining<=0){flash.classList.remove('strike');void flash.offsetWidth;flash.classList.add('strike');remaining=10000+Math.random()*20000;}},100)})();</script>"

def number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def forecast_days(raw: object) -> list[tuple[date, tuple[str, float, float]]]:
    """Ignore malformed/duplicate days, sort validated dates, cap at five."""
    days = {}
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        try:
            day = date.fromisoformat(row.get('date', ''))
        except (ValueError, TypeError):
            continue
        high, low = number(row.get('high')), number(row.get('low'))
        condition = row.get('condition')
        if high is None or low is None or not isinstance(condition, str) or condition not in SCENES:
            continue
        days.setdefault(day, (condition, high, low))
    return sorted(days.items())[:5]


def is_day_at(data, now):
    """Solar boundaries use the location's dates, independent of report age."""
    try:
        today = datetime.fromtimestamp(now, ZoneInfo(data['timezone'])).date().isoformat()
        for row in data.get('sun_times', []):
            if not isinstance(row, dict) or row.get('date') != today:
                continue
            rise, setting = number(row.get('sunrise')), number(row.get('sunset'))
            if rise is not None and setting is not None and rise < setting:
                return rise <= now < setting
    except (KeyError, TypeError, ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
        pass
    # Legacy/synthetic payloads have no solar schedule. Preserve provider
    # intent rather than substituting the host's timezone or invented hours.
    return data.get('is_day') is not False


def present(region, context, width_percent, settings, sky):
    snapshot = context.sources.get('weather') if context else None
    data = snapshot.data if snapshot and isinstance(snapshot.data, dict) else {}
    template = settings['template']
    key = BACKDROPS.get(template, 'default')
    half = width_percent < 100
    is_day = is_day_at(data, context.now) if context else data.get('is_day') is not False
    raw_condition = data.get('condition')
    condition = raw_condition if isinstance(raw_condition, str) and raw_condition in SCENES else 'unavailable'
    temperature = number(data.get('temperature'))
    # An explicit unavailable source suppresses retained values. Error sources
    # may retain their last successful report, always visibly labelled below.
    usable = temperature is not None and snapshot is not None and snapshot.state != 'unavailable'
    time_text = 'Local time unavailable'
    if context and isinstance(data.get('timezone'), str):
        try:
            local = datetime.fromtimestamp(context.now, ZoneInfo(data['timezone']))
            time_text = local.strftime('%A, %B %d<br>Local time · %I:%M %p %Z').replace(', 0', ', ')
        except (ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
            pass
    observed_at = number(data.get('observed_at'))
    stale = bool(snapshot and snapshot.expired) or bool(context and observed_at is not None and context.now - observed_at > 7200)
    degraded = bool(snapshot and (stale or snapshot.state == 'error')) or len(forecast_days(data.get('forecast'))) < 5
    long_place = isinstance(data.get('place'), str) and len(data['place']) > 32
    label = escape(str(settings['label']))
    label_html = f'<div class="eyebrow">{label}</div>' if label else ''
    place = escape(data.get('place', '') if isinstance(data.get('place'), str) else '')
    scenic = key.startswith('austin-')
    chicago = key == 'default' and (_is_chicago(data.get('place')) or data.get('bundled_locale') == 'chicago')
    nearby_austin = data.get('nearby_art') == 'austin'
    austin = key == 'default' and not chicago and (data.get('bundled_locale') == 'austin' or nearby_austin)
    locale = 'austin' if scenic else 'chicago' if chicago else ''
    scenery = austin_scenery(condition, settings.get('scenery', 'Automatic')) if scenic else ''
    image = f'austin/{key.removeprefix("austin-")}-{scenery}.png' if scenic else f'{key}-background.png'
    background = sky if key == 'default' else f'<img class="backdrop" src="/static/weather-templates/{image}" alt="">'
    motion_class = {'rain':'rain', 'heavy-rain':'rain', 'showers':'rain', 'drizzle':'rain',
                    'snow':'snow', 'heavy-snow':'snow', 'flurries':'snow',
                    'thunderstorm':'thunderstorms', 'thunderstorm-hail':'thunderstorms', 'haze':'haze'}.get(condition, '')
    if key == 'default' and motion_class in ('rain','snow','thunderstorms'):
        background = background.replace("<script>", _STORM_BANK.replace('class="storm-bank weather-motion"', 'class="storm-bank weather-motion" data-period="54"') + "<script>", 1)
    if key == 'default' and motion_class == 'thunderstorms':
        background += '<div class="storm-flash"><svg viewBox="0 0 640 480" aria-hidden="true"><path d="M460 0L420 65L444 61L397 130L419 124L375 215" fill="none" stroke="#e7f3ff" stroke-width="3"/><path d="M420 65L390 73L365 110" fill="none" stroke="#d6ecff" stroke-width="1.5"/></svg></div>'
    if chicago:
        phase = 'day' if is_day else 'night'
        background = f'<img class="backdrop" src="/static/weather-templates/chicago/skyline-{phase}.jpg" alt="">' + background
    if austin:
        locale = 'local-photo'
        scenery = austin_scenery(condition, 'Automatic')
        background = f'<img class="backdrop" src="/static/weather-templates/austin/skyline-{scenery}.png" alt="">' + background
    photo = data.get('locale_photo')
    photo_credit = 'Background: Austin skyline' if austin and nearby_austin else ''
    if key == 'default' and not chicago and not austin and isinstance(photo, dict):
        photo_key = photo.get('key', '')
        source = photo.get('source', '')
        license_url = photo.get('license_url', '')
        if (isinstance(photo_key, str) and re.fullmatch(r'[0-9a-f]{64}', photo_key)
                and isinstance(source, str) and source.startswith('https://commons.wikimedia.org/wiki/File:')
                and isinstance(license_url, str) and license_url.startswith('https://creativecommons.org/licenses/')):
            locale = 'local-photo'
            route = 'device-weather-photo' if snapshot.source_id == 'device_weather' else 'weather-photo'
            background = f'<img class="backdrop" src="/{route}/{photo_key}" alt="">' + background
            artist = escape(str(photo.get('artist', '')))
            license_name = escape(str(photo.get('license', '')))
            photo_credit = (f'<a class="photo-author" title="Photo by {artist}" href="{escape(source)}"'
                            f' target="_blank" rel="noopener noreferrer">Photo by {artist}</a>'
                            f' <span aria-hidden="true">·</span> '
                            f'<a href="{escape(license_url)}" target="_blank" rel="noopener noreferrer">{license_name}</a>')
    parts = [background, '<div class="veil"></div>',
             f'<header><div>{label_html}<div class="location">{place}</div></div>'
             f'<div class="date">{time_text}</div></header>']
    if usable:
        details = []
        for field, title, suffix in [('feels_like','Feels like','°'),('humidity_pct','Humidity','%'),
                                     ('wind_mph','Wind',' mph'),('uv_index','UV','')]:
            value = number(data.get(field))
            if value is not None and (field != 'wind_mph' or settings['showWind']):
                details.append(f'{title} {value:g}{suffix}')
        # Two lines, matching the selected compositions without inventing fields.
        metrics = '<br>'.join(' · '.join(details[i:i+2]) for i in range(0,len(details),2))
        current_icon = icon_svg(condition, is_day, animated=settings['animateCurrentIcon'] is True)
        parts.append(f'<main class="current"><div class="reading">{current_icon}'
                     f'<div class="temp">{temperature:g}<span class="unit">°</span></div></div>'
                     f'<div class="condition">{escape(condition_label(condition,is_day))}</div>'
                     f'<div class="metrics">{metrics}</div></main>')
        days = forecast_days(data.get('forecast'))
        parts.append('<div class="forecast">')
        for day, (daily_condition, high, low) in days:
            parts.append(f'<div class="cell" data-date="{day.isoformat()}"><div class="day">{day:%a}</div>'
                         f'{icon_svg(daily_condition,True)}<div class="range">{high:g}°'
                         f'<span class="low">{low:g}°</span></div></div>')
        parts.append('</div>')
        notices = []
        if snapshot.state == 'error': notices.append('Last known readings · source error')
        elif stale: notices.append('Stale · last known readings')
        reading_at = observed_at if observed_at is not None else number(snapshot.updated_at)
        caption = ''
        if reading_at is not None:
            try:
                reading_time = datetime.fromtimestamp(reading_at, ZoneInfo(data['timezone']))
                prefix = 'Readings as of' if observed_at is not None else 'Last source update'
                caption = f'{prefix} {reading_time:%b %d, %I:%M %p %Z}'
            except (KeyError, TypeError, ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
                pass
        if data.get('provider') == 'open-meteo':
            credit = ('<a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer">Open-Meteo</a>'
                      ' · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer">CC BY 4.0</a>')
            caption = f'{caption} · {credit}' if caption else f'Weather data: {credit}'
        if photo_credit:
            reading = f'<div>{caption}</div>' if caption else ''
            parts.append(f'<div class="reading-time">{reading}<div class="photo-credit">{photo_credit}</div></div>')
        elif caption:
            parts.append(f'<div class="reading-time">{caption}</div>')
        if len(days) < 5: notices.append('Forecast incomplete' if days else 'Forecast unavailable')
        if notices: parts.append(f'<div class="notice">{" · ".join(notices)}</div>')
    else:
        parts.append('<div class="empty"><strong>Weather unavailable</strong>'
                     '<span>Waiting for a successful source update.</span>'
                     '<span>No current readings or forecast.</span></div>')
    return (f'<div class="w-inner mode-{region.sizeMode} weather-fill" data-layout="{"half" if half else "full"}">'
            f'<div class="weather-template {key} {locale} {"degraded" if degraded else ""} {"long-place" if long_place else ""} {motion_class if key == "default" else ""} {"half" if half else "full"}" data-template="{escape(template)}" '
            f'data-motion="{settings["animation"]}" data-scenery="{scenery}" data-night="{str(not is_day).lower()}">'
            + ''.join(parts) + (_STORM_SCRIPT if key == 'default' and motion_class == 'thunderstorms' else '') + '</div></div>')
