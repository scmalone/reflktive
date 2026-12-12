// region-settings.js: A selected region's controls: settings form, fit, fallback, source row and setting commits.
// Shared scope with the other editor files; see README.md.

function selectHTML(id, options, selected) {
  return `<select id="${id}">${options.map(o => `<option value="${o}" ${o === selected ? 'selected' : ''}>${o}</option>`).join('')}</select>`;
}

function fitControlHTML(i, r) {
  const labels = { contain: 'Contain', cover: 'Cover', stretch: 'Stretch', actual: 'Actual pixels' };
  return `<div class="field"><label>Fit</label><div class="seg fit-seg">
    ${SIZE_MODES.map(mode => `<button type="button" data-fit="${mode}" data-region="${i}" aria-pressed="${r.sizeMode === mode}">${labels[mode]}</button>`).join('')}
  </div></div>`;
}

function settingsSpecFor(i) {
  if (!widgetSpecs || !scene || !scene.regions[i]) return null;
  return widgetSpecs[scene.regions[i].widget] || null;
}

function settingControlHTML(i, f, value) {
  const id = `setting-${i}-${f.key}`;
  const region = scene?.regions[i];
  const staticWeather = region?.widget === 'weather' && f.key === 'animation'
    && (region.settings?.template || 'Default') !== 'Default';
  const inactiveScenery = region?.widget === 'weather' && f.key === 'scenery'
    && !['Austin skyline', 'Austin Capitol'].includes(region.settings?.template);
  const attrs = `id="${escapeHTML(id)}" data-setting-region="${i}" data-setting-key="${escapeHTML(f.key)}"${staticWeather || inactiveScenery ? ` disabled aria-describedby="${id}-hint"` : ''}`;
  if (f.type === 'text') {
    return `<input ${attrs} type="text" maxlength="${f.maxLength}" value="${escapeHTML(value)}">`;
  }
  if (f.type === 'number') {
    const min = (f.minimum === null || f.minimum === undefined) ? '' : ` min="${f.minimum}"`;
    const max = (f.maximum === null || f.maximum === undefined) ? '' : ` max="${f.maximum}"`;
    return `<input ${attrs} type="number" step="any"${min}${max} value="${escapeHTML(value)}">`;
  }
  if (f.type === 'choice') {
    const options = f.choices.map(c =>
      `<option value="${escapeHTML(c)}"${c === value ? ' selected' : ''}>${escapeHTML(c)}</option>`).join('');
    return `<select ${attrs}>${options}</select>`;
  }
  if (f.type === 'boolean') {
    return `<input ${attrs} type="checkbox"${value ? ' checked' : ''}>`;
  }
  return '';
}

function settingsFormHTML(i) {
  if (specsFailed) {
    return `<div class="settings-form" data-settings-region="${i}"><div class="settings-unavailable">Settings unavailable</div></div>`;
  }
  const spec = settingsSpecFor(i);
  if (!spec || !spec.settings.length) return '';
  const r = scene.regions[i];
  const fields = spec.settings.map(f => {
    const has = Object.prototype.hasOwnProperty.call(r.settings || {}, f.key);
    const value = has ? r.settings[f.key] : f.default;
    const err = settingErrors.get(`${i}:${f.key}`);
    return `<div class="field setting-field">
      <label for="${escapeHTML(`setting-${i}-${f.key}`)}">${escapeHTML(f.label)}</label>
      ${settingControlHTML(i, f, value)}
      ${r.widget === 'weather' && f.key === 'animation' && !['Default', 'Automatic'].includes(r.settings?.template || 'Default')
        ? `<small id="setting-${i}-animation-hint">This template has no animation.</small>` : ''}
      ${r.widget === 'weather' && f.key === 'scenery'
        ? `<small id="setting-${i}-scenery-hint">${['Austin skyline', 'Austin Capitol'].includes(r.settings?.template)
          ? 'Scenery only; readings stay live. Night shading is automatic. Austin imagery does not change the weather location.'
          : 'Available with Austin skyline and Austin Capitol.'}</small>` : ''}
      <div class="setting-error" data-setting-error-region="${i}" data-setting-error-key="${escapeHTML(f.key)}"${err ? '' : ' hidden'}>${err ? escapeHTML(err.message) : ''}</div>
    </div>`;
  }).join('');
  return `<div class="settings-form" data-settings-region="${i}">${fields}</div>`;
}

function fallbackFieldHTML(i, r) {
  // A kind with no source_id and no capable-set membership (photo, video,
  // video_stream, plugin) can never degrade, so its select is disabled.
  // U22: consumer label and option names ("If unavailable, show", friendly
  // widget labels, None) - the op still carries the raw kind.
  const enabled = FALLBACK_CAPABLE.includes(r.widget);
  const options = [`<option value=""${r.fallback ? '' : ' selected'}>None</option>`]
    .concat(FALLBACK_CAPABLE.map(kind =>
      `<option value="${kind}"${r.fallback === kind ? ' selected' : ''}>${escapeHTML(labelFor(kind))}</option>`))
    .join('');
  return `<div class="field"><label>If unavailable, show</label><select id="fallback-${i}"${enabled ? '' : ' disabled'}>${options}</select></div>`;
}

// The tune rail's card for one region: the fields the U22 contract orders -
// schema form, position pad, fallback, then the kind-specific fields, then
// Remove. `data-region-controls` is the selector the existing gates share.
function regionControlsHTML(i) {
  const r = scene.regions[i];
  if (!r) return '';
  const isPhoto = r.widget === 'photo';
  const isMedia = r.widget === 'video' || r.widget === 'video_stream';
  return `<section class="region-controls" data-region-controls="${i}">
    ${settingsFormHTML(i)}
    ${fallbackFieldHTML(i, r)}
    ${isPhoto ? fitControlHTML(i, r) : ''}
    ${isPhoto ? `<div class="field"><label>Which photo</label>${selectHTML(`photoindex-${i}`, [0, 1, 2, 3, 4, 5, 6, 7, 8], r.photoIndex)}</div>` : ''}
    ${isMedia ? videoFieldsHTML() : ''}
    ${r.widget === 'timer' ? timerFieldsHTML(i) : ''}
    <div class="field"><button type="button" class="remove-widget" data-remove-region="${i}">Remove</button></div>
  </section>`;
}

function focusedSettingControl() {
  const el = document.activeElement;
  if (el && el.id === 'widgetSearch') return el;
  return el && el.closest && el.closest('.settings-form') ? el : null;
}

function sceneSetting(region, key) {
  const r = scene && scene.regions[region];
  return r && r.settings && Object.prototype.hasOwnProperty.call(r.settings, key)
    ? r.settings[key]
    : undefined;
}

// A scene whose stored value equals a commit's sent value acknowledges that
// commit: drop it from the pending queue and clear a satisfied inline error.
// The broadcast never names the op that produced it, so this value match is
// the acknowledgement.
function reconcileSettingCommits() {
  for (let i = pendingSettingOps.length - 1; i >= 0; i--) {
    const c = pendingSettingOps[i];
    if (sceneSetting(c.region, c.key) === c.value) pendingSettingOps.splice(i, 1);
  }
  for (const entry of Array.from(settingErrors.values())) {
    if (entry.sentValue === null) continue;
    if (sceneSetting(entry.region, entry.key) === entry.sentValue) {
      clearSettingError(entry.region, entry.key);
    }
  }
}

function settingErrorDiv(region, key) {
  return document.querySelector(
    `.setting-error[data-setting-error-region="${region}"][data-setting-error-key="${key}"]`
  );
}

function setSettingError(region, key, message, sentValue) {
  settingErrors.set(`${region}:${key}`, { region, key, message, sentValue });
  const div = settingErrorDiv(region, key);
  if (div) {
    div.hidden = false;
    div.textContent = message;
  }
}

function clearSettingError(region, key) {
  if (!settingErrors.delete(`${region}:${key}`)) return;
  const div = settingErrorDiv(region, key);
  if (div) {
    div.hidden = true;
    div.textContent = '';
  }
}

function commitSetting(el, region, key) {
  const spec = settingsSpecFor(region);
  const field = spec && spec.settings.find(f => f.key === key);
  if (!field) return;
  let value;
  if (field.type === 'boolean') {
    value = el.checked;
  } else if (field.type === 'number') {
    const raw = el.value.trim();
    const parsed = Number(raw);
    if (raw === '' || Number.isNaN(parsed)) {
      // Local rejection: an empty or non-numeric box sends nothing.
      setSettingError(region, key, 'Enter a number', null);
      return;
    }
    value = parsed;
  } else {
    value = el.value;
  }
  pendingSettingOps.push({ region, key, value });
  sendOp({ type: 'setWidgetSetting', region, key, value });
}

// --- S06: source status for the selected region ---------------------------
// Read-only /sources snapshots, fetched when a source-bound region is shown
// and at most every SOURCES_REFRESH_MS. Selection alone sends no ops.
function sourceIdFor(r) {
  const info = WIDGET_INFO[r.widget];
  if (!info || !info.sourceId) return null;
  if (info.sourceId === 'push:') {
    const dataset = r.settings && r.settings.dataset;
    return dataset ? `push:${dataset}` : null;
  }
  return info.sourceId;
}

function sourceRowHTML(r) {
  const info = WIDGET_INFO[r.widget];
  if (!info) return '<div class="source-row" data-source-state="none"><span class="source-label">Source</span><span>Template data pushed by its program</span></div>';
  if (!info.sourceId) return `<div class="source-row" data-source-state="none"><span class="source-label">Source</span><span>${escapeHTML(info.needs)}</span></div>`;
  const id = sourceIdFor(r);
  let state;
  if (!id) state = 'No dataset chosen';
  else if (sourcesFailed) state = 'Status unavailable';
  else if (!sourceSnapshots) state = 'Checking status…';
  else {
    const snap = sourceSnapshots[id];
    state = !snap ? 'No data yet' : (snap.expired ? 'Stale' : ({ active: 'Active', idle: 'Idle', unavailable: 'Unavailable', error: 'Error' }[snap.state] || snap.state));
  }
  const link = id ? `<button type="button" class="source-link" data-goto-source="${escapeHTML(id)}">View source</button>` : '';
  return `<div class="source-row" data-source-state="${escapeHTML(state)}"><span class="source-label">Source</span><span>${escapeHTML(info.needs)}</span><span class="source-state">${escapeHTML(state)}</span>${link}</div>`;
}
