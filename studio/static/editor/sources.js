// sources.js: Sources space and the /sources and /source-settings loaders.
// Shared scope with the other editor files; see README.md.

// /sources snapshots for the inspector's source row; read-only, refetched at
// most every SOURCES_REFRESH_MS when a source-bound region is selected.
let sourceSnapshots = null;
let sourceSettings = null;
let sourceSettingsPending = false;
let sourceSettingsFailed = false;
let sourceSetupNotice = '';
let weatherMatches = [];
let weatherSearchPending = false;
let weatherSearchNotice = '';
let sourceDrafts = { weatherQuery: '', weatherPlace: '', weatherLocation: '', weatherPhotoCity: null, weatherOnlinePhoto: false, weatherFollowDevice: false, sportsEnabled: false, sportsTeams: [], sportsForm: { label: '', sport: '', league: '', team_id: '', abbr: '' }, usageEnabled: false, usageProviders: ['codex', 'claude'], retainExecutable: false };
let sourceDraftsInitialized = false;
let sourceDraftsDirty = { weather: false, sports: false, usage: false };
let sourcesFailed = false;
let sourcesPending = false;
let sourcesAt = 0;
let sourcesNow = null;
const SOURCES_REFRESH_MS = 5000;
function ensureSources() {
  if (browserOpen || sourcesPending) return;
  const i = selectedRegionIndex();
  const r = i !== null ? scene.regions[i] : null;
  if (!r || inspectorScope !== 'region' || !WIDGET_INFO[r.widget] || !WIDGET_INFO[r.widget].sourceId) return;
  if (Date.now() - sourcesAt < SOURCES_REFRESH_MS) return;
  loadSources();
}

let sourcesSeq = 0;
function loadSources() {
  const seq = ++sourcesSeq;
  sourcesPending = true;
  sourcesAt = Date.now();
  fetch('/sources').then(response => {
    if (!response.ok) throw new Error(`status ${response.status}`);
    return response.json();
  }).then(payload => {
    if (seq !== sourcesSeq) return;
    sourceSnapshots = payload.sources || {};
    sourcesNow = typeof payload.now === 'number' ? payload.now : null;
    sourcesFailed = false;
  }).catch(() => {
    if (seq === sourcesSeq) sourcesFailed = true;
  }).finally(() => {
    if (seq !== sourcesSeq) return;
    sourcesPending = false;
    if (focusedSettingControl() || browserOpen) return;
    if (activeSpace === 'sources') renderSourcesKeepingFocus();
    else if (!debugMode) patchNormalWeatherLocation(); else render();
  });
}

// S08: the Sources space refreshes on the same cadence as the inspector row.
function ensureSourcesSpace() {
  if (activeSpace !== 'sources' || sourcesPending) return;
  loadSourceSettings();
  loadProviders();
  if (Date.now() - sourcesAt < SOURCES_REFRESH_MS) return;
  loadSources();
}

setInterval(ensureSourcesSpace, 2000);

function loadSourceSettings() {
  if (sourceSettingsPending || (sourceSettings && Date.now() - sourceSettingsAt < SOURCES_REFRESH_MS)) return;
  const seq = ++sourceSettingsSeq;
  sourceSettingsPending = true;
  sourceSettingsAt = Date.now();
  fetch('/source-settings').then(response => {
    if (!response.ok) throw new Error('settings unavailable');
    return response.json();
  }).then(payload => {
    if (seq !== sourceSettingsSeq) return;
    sourceSettings = payload;
    sourceSettingsFailed = false;
  }).catch(() => {
    if (seq === sourceSettingsSeq) sourceSettingsFailed = true;
  }).finally(() => {
    if (seq !== sourceSettingsSeq) return;
    sourceSettingsPending = false;
    if (activeSpace === 'sources') renderSourcesKeepingFocus();
    else if (!debugMode) patchNormalWeatherLocation();
  });
}

let sourceSettingsSeq = 0;
let sourceSettingsAt = 0;

// --- S08: the Sources space ------------------------------------------------
// Read-only. Every field comes from /sources (state, updated_at, last_kind,
// error, expired, and the payload's key names); consumers come from the draft
// scene and from /why's displayed regions. /sources reports no provider and
// no refresh schedule, so neither is shown. Saved scenes other than the
// selected one expose only their layout, so their widgets are not listed.
const SOURCE_STATE_LABELS = { active: 'Active', idle: 'Idle', unavailable: 'Unavailable', error: 'Error', stale: 'Stale', missing: 'No data yet' };
const openSourceDetails = new Set();
let focusSourceId = null;

function sourceCardState(snapshot) {
  if (!snapshot) return 'missing';
  return snapshot.expired ? 'stale' : snapshot.state;
}

function sourceAgeText(updatedAt) {
  if (updatedAt === null || updatedAt === undefined) return 'No update recorded';
  if (sourcesNow === null) return 'Updated at an unknown time';
  const seconds = Math.max(0, Math.round(sourcesNow - updatedAt));
  if (seconds < 60) return `Updated ${seconds} s ago`;
  if (seconds < 3600) return `Updated ${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `Updated ${Math.round(seconds / 3600)} h ago`;
  return `Updated ${Math.round(seconds / 86400)} d ago`;
}

// { scope, region (1-based), widget, source|null } for every source-bound
// region the draft scene and the displayed scene hold. Template widgets have
// no WIDGET_INFO entry; they bind `push:<dataset>` like push_data does.
function sourceConsumers() {
  const list = [];
  if (scene) {
    scene.regions.forEach((r, i) => {
      if (!r) return;
      const info = WIDGET_INFO[r.widget];
      if (info && !info.sourceId) return;
      const dataset = r.settings && r.settings.dataset;
      list.push({ scope: 'Draft', region: i + 1, widget: r.widget, source: info ? sourceIdFor(r) : (dataset ? `push:${dataset}` : null) });
    });
  }
  if (whyData && !whyFailed && Array.isArray(whyData.regions)) {
    whyData.regions.forEach(r => {
      if (!r.widget || !r.source) return;
      list.push({ scope: 'On the display', region: r.index + 1, widget: r.widget, source: r.source });
    });
  }
  return list;
}

function sourceCardHTML(id, snapshot, consumers) {
  const key = sourceCardState(snapshot);
  const label = SOURCE_STATE_LABELS[key] || key;
  const updated = snapshot ? `<span class="source-updated">${escapeHTML(sourceAgeText(snapshot.updated_at))}</span>` : '';
  let reason = '';
  if (!snapshot) reason = '<p class="source-reason">Studio has not heard from this source yet, so there is no status to show.</p>';
  else if (snapshot.error) reason = `<p class="source-reason">${escapeHTML(snapshot.error)}</p>`;
  else if (key === 'stale') reason = '<p class="source-reason">This source has been silent longer than its allowed gap, so the display treats it as out of date.</p>';
  else if (key === 'unavailable') reason = '<p class="source-reason">The source reports it is unavailable.</p>';
  const kind = snapshot && snapshot.last_kind ? `<span class="source-kind">Last event: ${escapeHTML(snapshot.last_kind)}</span>` : '';
  const keys = snapshot && snapshot.data ? Object.keys(snapshot.data) : [];
  const fields = snapshot
    ? `<details data-source-details="${escapeHTML(id)}" ${openSourceDetails.has(id) ? 'open' : ''}><summary>Data fields</summary>
        <p class="source-fields">${keys.length ? `Fields: ${keys.map(escapeHTML).join(', ')}` : 'No data fields.'}</p>
        <p class="behavior-note">Values are not shown here.</p></details>`
    : '';
  const used = consumers.length
    ? `<ul class="source-consumers">${consumers.map(c => `<li>${c.scope} &middot; Region ${c.region} &middot; ${escapeHTML(labelFor(c.widget))}${id.startsWith('push:') ? ' (dataset chosen in the widget settings)' : ''}</li>`).join('')}</ul>`
    : '<p class="behavior-note">No widget in the draft or on the display reads this source.</p>';
  return `<li class="source-card" data-source-id="${escapeHTML(id)}" data-source-state="${escapeHTML(key)}" tabindex="-1">
    <div class="source-card-head"><h3>${escapeHTML(id)}</h3><span class="source-state-label">${escapeHTML(label)}</span></div>
    <div class="source-meta">${updated}${kind}</div>${reason}${used}${fields}</li>`;
}

function setupWeatherHTML() {
  const weather = sourceSettings && sourceSettings.weather ? sourceSettings.weather : {};
  const currentPlace = weather.configured ? weather.place : 'Not configured';
  const matches = weatherMatches.map((match, index) => `<button type="button" class="source-match" data-weather-match="${index}">${escapeHTML(match.place)} <span>${escapeHTML(match.location)}</span></button>`).join('');
  return `<section class="source-setup-card" aria-labelledby="weather-setup-title">
    <h2 id="weather-setup-title">Weather</h2><p class="behavior-note">${escapeHTML(currentPlace)}. Weather uses Open-Meteo and refreshes at most hourly.</p>
    <label for="weatherPlaceSearch">City or ZIP code</label><div class="source-form-row"><input id="weatherPlaceSearch" maxlength="80" autocomplete="off" value="${escapeHTML(sourceDrafts.weatherQuery)}"><button type="button" data-weather-search ${weatherSearchPending ? 'disabled' : ''}>${weatherSearchPending ? 'Searching…' : 'Find places'}</button></div>
    <p class="behavior-note">Search runs only when you select Find places. The text you enter is sent to Open-Meteo for this lookup. ${matches ? 'Choose the matching city below.' : escapeHTML(weatherSearchNotice)}</p>
    ${matches ? `<div class="source-match-list">${matches}</div>` : ''}
    <label for="weatherPlace">Display label</label><input id="weatherPlace" maxlength="80" value="${escapeHTML(sourceDrafts.weatherPlace)}">
    <label for="weatherLocation">Coordinates (latitude, longitude)</label><input id="weatherLocation" maxlength="48" placeholder="30.2672,-97.7431" value="${escapeHTML(sourceDrafts.weatherLocation)}">
    <p class="behavior-note">You can enter coordinates directly when lookup is unavailable.</p>
    <label class="source-check"><input id="weatherFollowDevice" type="checkbox" ${sourceDrafts.weatherFollowDevice ? 'checked' : ''}> Allow Automatic Weather to follow this Mac</label>
    <p class="behavior-note">Use the Automatic Weather style. macOS resolves the current city, and Studio sends approximate coordinates to Open-Meteo for the forecast. This works with the editor closed.</p>
    <label class="source-check"><input id="weatherOnlinePhoto" type="checkbox" ${sourceDrafts.weatherOnlinePhoto ? 'checked' : ''} ${sourceDrafts.weatherPhotoCity || sourceDrafts.weatherFollowDevice ? '' : 'disabled'}> Find a local photo online when bundled art is unavailable</label>
    <p class="behavior-note">Choose a saved city or allow device location to enable photo lookup. Studio sends the city and its public place ID to Wikimedia.</p>
    <button type="button" data-save-source="weather">Save weather</button>
    <p class="behavior-note source-credit">Geocoding by <a href="https://open-meteo.com/en/docs/geocoding-api" target="_blank" rel="noopener">Open-Meteo</a>, using GeoNames under <a href="https://open-meteo.com/en/licence" target="_blank" rel="noopener">CC BY 4.0</a>. Review <a href="https://open-meteo.com/en/terms" target="_blank" rel="noopener">Open-Meteo terms</a>.</p>
  </section>`;
}

function setupSportsHTML() {
  const rows = sourceDrafts.sportsTeams.map((team, index) => `<li><span>${escapeHTML(team.label)} · ${escapeHTML(team.sport)}/${escapeHTML(team.league)} · ${escapeHTML(team.abbr)}</span><button type="button" data-remove-team="${index}" aria-label="Remove ${escapeHTML(team.label)}">Remove</button></li>`).join('');
  return `<section class="source-setup-card" aria-labelledby="sports-setup-title">
    <h2 id="sports-setup-title">Sports scores</h2><p class="behavior-note">Optional. Uses ESPN's public scoreboard identifiers. When off, Studio sends no sports requests.</p>
    <label class="source-check"><input id="sportsEnabled" type="checkbox" ${sourceDrafts.sportsEnabled ? 'checked' : ''}> Enable followed teams</label>
    <ul class="source-team-list">${rows || '<li>No teams added.</li>'}</ul>
    <div class="source-team-fields"><label for="teamLabel">Team name</label><input id="teamLabel" maxlength="80" placeholder="Austin FC" value="${escapeHTML(sourceDrafts.sportsForm.label)}">
      <label for="teamSport">Sport</label><input id="teamSport" maxlength="64" placeholder="soccer" value="${escapeHTML(sourceDrafts.sportsForm.sport)}">
      <label for="teamLeague">League</label><input id="teamLeague" maxlength="64" placeholder="usa.1" value="${escapeHTML(sourceDrafts.sportsForm.league)}">
      <label for="teamId">ESPN team ID</label><input id="teamId" maxlength="64" placeholder="20906" value="${escapeHTML(sourceDrafts.sportsForm.team_id)}">
      <label for="teamAbbr">Abbreviation</label><input id="teamAbbr" maxlength="64" placeholder="ATX" value="${escapeHTML(sourceDrafts.sportsForm.abbr)}">
      <button type="button" data-add-team>Add team</button></div>
    <button type="button" data-save-source="sports">Save sports</button>
  </section>`;
}

function setupUsageHTML() {
  const usage = sourceSettings && sourceSettings.usage ? sourceSettings.usage : {};
  const state = usage.incomplete ? 'Provider setup is incomplete.' : usage.enabled ? 'Configured.' : 'Off.';
  return `<section class="source-setup-card" aria-labelledby="usage-setup-title">
    <h2 id="usage-setup-title">AI usage</h2><p class="behavior-note">${state} Optional; uses your existing quota helper without refreshing credentials.</p>
    <label class="source-check"><input id="usageEnabled" type="checkbox" ${sourceDrafts.usageEnabled ? 'checked' : ''}> Enable usage</label>
    <fieldset><legend>Providers</legend><label class="source-check"><input type="checkbox" data-usage-provider="codex" ${sourceDrafts.usageProviders.includes('codex') ? 'checked' : ''}> Codex</label><label class="source-check"><input type="checkbox" data-usage-provider="claude" ${sourceDrafts.usageProviders.includes('claude') ? 'checked' : ''}> Claude</label></fieldset>
    <p class="behavior-note">The existing quota helper command stays in local source settings. Reflktive never sends the command path from this page.</p>
    <button type="button" data-save-source="usage">Save usage</button>
  </section>`;
}

function setupSourcesHTML() {
  if (sourceSettingsPending && !sourceSettings) return '<p class="behavior-note" role="status">Loading source setup…</p>';
  if (sourceSettingsFailed && !sourceSettings) return '<p class="behavior-note" role="status">Source setup could not be loaded. Retry by reopening Sources.</p>';
  if (!sourceSettings) return '';
  if (!sourceDraftsInitialized) {
    const weather = sourceSettings.weather || {};
    const sports = sourceSettings.sports || {};
    const usage = sourceSettings.usage || {};
    sourceDrafts.weatherPlace = weather.place || '';
    sourceDrafts.weatherLocation = weather.location || '';
    sourceDrafts.weatherPhotoCity = weather.photo_city || null;
    sourceDrafts.weatherFollowDevice = weather.follow_device === true;
    sourceDrafts.weatherOnlinePhoto = weather.online_photo === true;
    sourceDrafts.sportsEnabled = !!sports.enabled;
    sourceDrafts.sportsTeams = Array.isArray(sports.teams) ? sports.teams.slice() : [];
    sourceDrafts.usageEnabled = !!usage.enabled;
    sourceDrafts.usageProviders = usage.providers && usage.providers.length ? usage.providers.slice() : ['codex', 'claude'];
    sourceDrafts.retainExecutable = !!usage.custom_executable;
    sourceDraftsInitialized = true;
  }
  const notice = sourceSetupNotice ? `<p class="source-setup-notice" role="status">${escapeHTML(sourceSetupNotice)}</p>` : '';
  const paused = editsPaused();
  const pauseNote = paused ? '<p class="source-setup-notice" role="status">Source changes are paused until Studio reconnects and sends current state.</p>' : '';
  return `<section class="source-setup" aria-labelledby="source-setup-title"><h2 id="source-setup-title">Set up sources</h2>${pauseNote}${notice}${setupWeatherHTML()}${setupSportsHTML()}${setupUsageHTML()}</section>`;
}

function sourcesViewHTML() {
  let body;
  if (sourcesFailed && !sourceSnapshots) {
    body = '<p class="behavior-note" role="status">Source status could not be loaded, so nothing is known about the sources right now. It tries again every few seconds.</p>';
  } else if (!sourceSnapshots) {
    body = '<p class="behavior-note" role="status">Loading sources&hellip;</p>';
  } else {
    const consumers = sourceConsumers();
    const ids = Object.keys(sourceSnapshots);
    consumers.forEach(c => { if (c.source && !ids.includes(c.source)) ids.push(c.source); });
    const dynamic = consumers.filter(c => !c.source);
    const cards = ids.sort().map(id => sourceCardHTML(id, sourceSnapshots[id], consumers.filter(c => c.source === id))).join('');
    const unbound = dynamic.length
      ? `<section aria-labelledby="src-dynamic"><h2 id="src-dynamic">Not bound to a source</h2>
          <ul class="source-dynamic">${dynamic.map(c => `<li>${c.scope} &middot; Region ${c.region} &middot; ${escapeHTML(labelFor(c.widget))}: no dataset chosen, so it reads no source yet</li>`).join('')}</ul></section>`
      : '';
    const banner = sourcesFailed ? '<p class="behavior-note" role="status">Source status could not be refreshed. These cards show the last known data and may be out of date.</p>' : '';
    const whyNote = whyFailed ? '<p class="behavior-note">What the display reads could not be loaded, so only the draft is listed as a consumer.</p>' : '';
    body = `${banner}${whyNote}${ids.length ? `<ul class="source-list">${cards}</ul>` : '<p class="behavior-note">No sources have reported yet.</p>'}${unbound}
      <p class="behavior-note">Draft is the scene being edited; On the display lists the scene Studio has chosen to show. It does not confirm what is on the physical panel. Other saved scenes are not listed because the runtime reports only their layout.</p>
      <p class="behavior-note">Studio polls enabled sources itself. Save a source below to apply its validated settings and request one fresh poll.</p>${setupSourcesHTML()}${providersSectionHTML()}`;
  }
  return `<main class="behavior-view sources-view" aria-label="Sources">
    <div class="behavior-inner" data-space-view="sources">
      <h1>Sources</h1>
      <p class="behavior-lede">What feeds the widgets, how fresh it is, and what is broken.</p>
      ${body}
    </div>
  </main>`;
}

function gotoSource(id) {
  whyDrawerOpen = false;
  inspectorOpen = false;
  focusSourceId = id;
  if (activeSpace !== 'sources') setSpace('sources'); else render();
  focusSourceCard();
}

function focusSourceCard() {
  if (focusSourceId === null) return;
  const target = Array.from(document.querySelectorAll('.source-card')).find(el => el.dataset.sourceId === focusSourceId);
  if (!target) return;
  focusSourceId = null;
  target.scrollIntoView({ block: 'center' });
  target.focus();
}

function renderSourcesKeepingFocus() {
  const active = document.activeElement;
  const card = active && active.closest ? active.closest('.source-card') : null;
  const keep = card ? card.dataset.sourceId : null;
  const summary = active && active.tagName === 'SUMMARY' && active.parentElement ? active.parentElement.dataset.sourceDetails : null;
  const focusId = active && active.id ? active.id : null;
  const selectionStart = active && typeof active.selectionStart === 'number' ? active.selectionStart : null;
  const selectionEnd = active && typeof active.selectionEnd === 'number' ? active.selectionEnd : null;
  const space = active && active.closest ? active.closest('[data-space-go]') : null;
  const spaceGo = space ? space.dataset.spaceGo : null;
  render();
  if (focusId && document.getElementById(focusId)) {
    const target = document.getElementById(focusId);
    target.focus();
    if (selectionStart !== null && typeof target.setSelectionRange === 'function') target.setSelectionRange(selectionStart, selectionEnd);
    return;
  }
  if (spaceGo) { document.querySelector(`[data-space-go="${spaceGo}"]`)?.focus(); return; }
  if (summary) { document.querySelector(`[data-source-details="${summary}"] summary`)?.focus(); return; }
  if (keep !== null) {
    focusSourceId = keep;
    focusSourceCard();
  }
}

function wireSources() {
  const mutationsPaused = editsPaused();
  document.querySelectorAll('.source-setup-card [data-weather-search], .source-setup-card [data-add-team], .source-setup-card [data-remove-team], .source-setup-card [data-save-source]').forEach(button => { button.disabled = mutationsPaused; });
  document.querySelectorAll('[data-goto-source]').forEach(button => {
    button.onclick = () => gotoSource(button.dataset.gotoSource);
  });
  document.querySelectorAll('[data-source-details]').forEach(details => {
    details.ontoggle = () => {
      if (details.open) openSourceDetails.add(details.dataset.sourceDetails);
      else openSourceDetails.delete(details.dataset.sourceDetails);
    };
  });
  const search = document.querySelector('[data-weather-search]');
  if (search) search.onclick = () => {
    if (editsPaused()) return;
    const input = document.getElementById('weatherPlaceSearch');
    sourceDrafts.weatherQuery = input ? input.value : '';
    weatherSearchPending = true;
    weatherSearchNotice = '';
    renderSourcesKeepingFocus();
    fetch(`/source-settings/weather/search?q=${encodeURIComponent(sourceDrafts.weatherQuery)}`).then(async response => {
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || 'Place lookup failed. Enter coordinates instead.');
      weatherMatches = Array.isArray(payload.matches) ? payload.matches : [];
      weatherSearchNotice = weatherMatches.length ? '' : 'No matches found. Enter coordinates directly.';
    }).catch(error => { weatherMatches = []; weatherSearchNotice = error.message || 'Place lookup failed. Enter coordinates instead.'; }).finally(() => {
      weatherSearchPending = false;
      renderSourcesKeepingFocus();
    });
  };
  document.querySelectorAll('[data-weather-match]').forEach(button => {
    button.onclick = () => {
      const match = weatherMatches[Number(button.dataset.weatherMatch)];
      if (!match) return;
      sourceDrafts.weatherPlace = match.place;
      sourceDrafts.weatherLocation = match.location;
      sourceDrafts.weatherPhotoCity = match.photo_city || null;
      if (!sourceDrafts.weatherPhotoCity && !sourceDrafts.weatherFollowDevice) sourceDrafts.weatherOnlinePhoto = false;
      sourceDraftsDirty.weather = true;
      weatherMatches = [];
      renderSourcesKeepingFocus();
    };
  });
  ['weatherPlaceSearch', 'weatherPlace', 'weatherLocation'].forEach(id => {
    const input = document.getElementById(id);
    if (!input) return;
    input.oninput = () => {
      sourceDraftsDirty.weather = true;
      if (id === 'weatherPlaceSearch') sourceDrafts.weatherQuery = input.value;
      if (id === 'weatherPlace') sourceDrafts.weatherPlace = input.value;
      if (id === 'weatherLocation') {
        sourceDrafts.weatherLocation = input.value;
        sourceDrafts.weatherPhotoCity = null;
        if (!sourceDrafts.weatherFollowDevice) {
          sourceDrafts.weatherOnlinePhoto = false;
          const photo = document.getElementById('weatherOnlinePhoto');
          if (photo) {
            photo.checked = false;
            photo.disabled = true;
          }
        }
      }
    };
  });
  const followDevice = document.getElementById('weatherFollowDevice');
  const weatherPhoto = document.getElementById('weatherOnlinePhoto');
  if (followDevice) followDevice.onchange = () => {
    sourceDrafts.weatherFollowDevice = followDevice.checked;
    sourceDraftsDirty.weather = true;
    const photoAllowed = followDevice.checked || !!sourceDrafts.weatherPhotoCity;
    if (!photoAllowed) {
      sourceDrafts.weatherOnlinePhoto = false;
      weatherPhoto.checked = false;
    }
    weatherPhoto.disabled = !photoAllowed;
  };
  if (weatherPhoto) weatherPhoto.onchange = () => {
    sourceDrafts.weatherOnlinePhoto = weatherPhoto.checked;
    sourceDraftsDirty.weather = true;
  };
  const sportsEnabled = document.getElementById('sportsEnabled');
  if (sportsEnabled) sportsEnabled.onchange = () => { sourceDrafts.sportsEnabled = sportsEnabled.checked; sourceDraftsDirty.sports = true; };
  const addTeam = document.querySelector('[data-add-team]');
  ['teamLabel', 'teamSport', 'teamLeague', 'teamId', 'teamAbbr'].forEach((id, index) => {
    const input = document.getElementById(id);
    if (!input) return;
    const key = ['label', 'sport', 'league', 'team_id', 'abbr'][index];
    input.oninput = () => { sourceDrafts.sportsForm[key] = input.value; sourceDraftsDirty.sports = true; };
  });
  if (addTeam) addTeam.onclick = () => {
    if (editsPaused()) return;
    const value = id => (document.getElementById(id)?.value || '').trim();
    const label = value('teamLabel'); const sport = value('teamSport'); const league = value('teamLeague'); const team_id = value('teamId'); const abbr = value('teamAbbr');
    if (!label || !sport || !league || !team_id || !abbr || sourceDrafts.sportsTeams.length >= 32) {
      sourceSetupNotice = 'Enter all five team fields. Up to 32 teams are supported.';
    } else {
      const keyBase = `${abbr}-${team_id}`.toLowerCase().replace(/[^a-z0-9_.-]/g, '-').slice(0, 64);
      sourceDrafts.sportsTeams.push({ key: keyBase, label, sport, league, team_id, abbr, goal_toasts: false, final_toasts: false });
      sourceDrafts.sportsForm = { label: '', sport: '', league: '', team_id: '', abbr: '' };
      sourceDraftsDirty.sports = true;
      sourceSetupNotice = '';
    }
    renderSourcesKeepingFocus();
  };
  document.querySelectorAll('[data-remove-team]').forEach(button => {
    button.onclick = () => { sourceDrafts.sportsTeams.splice(Number(button.dataset.removeTeam), 1); sourceDraftsDirty.sports = true; renderSourcesKeepingFocus(); };
  });
  document.querySelectorAll('[data-usage-provider]').forEach(input => {
    input.onchange = () => {
      const provider = input.dataset.usageProvider;
      sourceDrafts.usageProviders = input.checked ? [...new Set([...sourceDrafts.usageProviders, provider])] : sourceDrafts.usageProviders.filter(item => item !== provider);
      sourceDraftsDirty.usage = true;
    };
  });
  const usageEnabled = document.getElementById('usageEnabled');
  if (usageEnabled) usageEnabled.onchange = () => { sourceDrafts.usageEnabled = usageEnabled.checked; sourceDraftsDirty.usage = true; };
  document.querySelectorAll('[data-save-source]').forEach(button => {
    button.onclick = async () => {
      if (editsPaused()) return;
      const section = button.dataset.saveSource;
      sourceSetupNotice = '';
      let value;
      if (section === 'weather') {
        sourceDrafts.weatherPlace = document.getElementById('weatherPlace')?.value.trim() || '';
        sourceDrafts.weatherLocation = document.getElementById('weatherLocation')?.value.trim() || '';
        value = { location: sourceDrafts.weatherLocation, place: sourceDrafts.weatherPlace };
        if (sourceDrafts.weatherPhotoCity) value.photo_city = sourceDrafts.weatherPhotoCity;
        if (sourceDrafts.weatherPhotoCity || sourceDrafts.weatherFollowDevice) {
          value.online_photo = sourceDrafts.weatherOnlinePhoto;
        }
        if (sourceDrafts.weatherFollowDevice) value.follow_device = true;
      } else if (section === 'sports') {
        value = { enabled: sourceDrafts.sportsEnabled, teams: sourceDrafts.sportsTeams };
      } else {
        value = { enabled: sourceDrafts.usageEnabled, providers: sourceDrafts.usageProviders };
        if (sourceSettings?.usage?.custom_executable) value.retain_executable = true;
      }
      button.disabled = true;
      try {
        const response = await fetch(`/source-settings/${section}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.detail || 'Settings could not be saved.');
        sourceDraftsDirty[section] = false;
        sourceSetupNotice = 'Saved. A fresh poll was requested; source status will update when it completes.';
        sourceSettings = null;
        sourceSettingsAt = 0;
        sourceSettingsPending = false;
        sourceSettingsFailed = false;
        loadSourceSettings();
        sourcesAt = 0;
        loadSources();
      } catch (error) {
        sourceSetupNotice = error.message || 'Settings could not be saved.';
      } finally {
        button.disabled = false;
        renderSourcesKeepingFocus();
      }
    };
  });
  wireProviders();
  focusSourceCard();
}
