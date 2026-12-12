// normal-widget-panels.js: Normal editor's per-widget panels (Clock, Weather, System health, Timer, Photo) and their button controls.
// Shared scope with the other editor files; see README.md.

// Clock size is stored as the existing 40-200 percent. The four names map to
// these numbers; any other stored value shows as its nearest name and is not
// rewritten until a button is clicked.
const NORMAL_CLOCK_SIZES = [
  { value: 70, label: 'Small' },
  { value: 100, label: 'Medium' },
  { value: 140, label: 'Large' },
  { value: 180, label: 'Extra large' },
];
const NORMAL_TIMER_QUICK = [5, 15, 25, 45];
const NORMAL_SYSTEM_METRICS = [['cpu', 'CPU'], ['memory', 'Memory'], ['battery', 'Battery'], ['disk', 'Disk'], ['network', 'Network']];
const NORMAL_AUSTIN_STYLES = ['Austin skyline', 'Austin Capitol'];
const NORMAL_FIT_LABELS = { contain: 'Show whole photo', cover: 'Fill and crop', stretch: 'Stretch', actual: 'Original size' };
const NORMAL_SAVED_MS = 2200;
let normalSavedTimers = {};
let normalMetricsSent = null;       // { region, value } until the scene shows it

// --- Small controls ----------------------------------------------------------
function normalNearestClockSize(value) {
  const number = Number(value);
  let best = NORMAL_CLOCK_SIZES[1];
  NORMAL_CLOCK_SIZES.forEach(size => {
    if (Math.abs(size.value - number) < Math.abs(best.value - number)) best = size;
  });
  return best.value;
}

function normalChoicePressed(key, optionValue, current) {
  if (key === 'size') return normalNearestClockSize(current) === Number(optionValue);
  return String(optionValue) === String(current);
}

function normalFieldShell(index, key, label, inner, when = '') {
  const error = normalFieldErrors.get(`${index}:${key}`);
  const whenAttrs = when ? ` data-oc-when="${when}" data-oc-when-region="${index}" ${normalWhen(when, index) ? '' : 'hidden'}` : '';
  return `<div class="oc-field"${whenAttrs}>
    ${label ? `<div class="oc-field-label"><span>${escapeHTML(label)}</span><span class="oc-saved" data-oc-saved-for="${escapeHTML(key)}" role="status" hidden>Saved</span></div>` : ''}
    ${inner}
    <div class="oc-field-error" data-oc-error-region="${index}" data-oc-error-key="${escapeHTML(key)}" ${error ? '' : 'hidden'}>${error ? escapeHTML(error) : ''}</div>
  </div>`;
}

function normalChoiceButtonsHTML(index, key, label, options, type = 'string') {
  const current = normalFieldValue(index, key);
  return `<div class="oc-seg" role="group" aria-label="${escapeHTML(label)}">${options.map(option => `<button type="button" data-oc-choice data-setting-region="${index}" data-setting-key="${escapeHTML(key)}" data-value="${escapeHTML(option.value)}" data-type="${type}" aria-pressed="${normalChoicePressed(key, option.value, current)}">${escapeHTML(option.label)}</button>`).join('')}</div>`;
}

function normalChoiceField(index, key, label, options, type = 'string', when = '') {
  return normalFieldShell(index, key, label, normalChoiceButtonsHTML(index, key, label, options, type), when);
}

function normalSwitchField(index, key, label, when = '') {
  const on = !!normalFieldValue(index, key);
  const inner = `<button type="button" role="switch" class="oc-switch" data-oc-switch data-setting-region="${index}" data-setting-key="${escapeHTML(key)}" aria-checked="${on}"><span class="oc-switch-track" aria-hidden="true"></span><span>${escapeHTML(label)}</span></button>`;
  const error = normalFieldErrors.get(`${index}:${key}`);
  const whenAttrs = when ? ` data-oc-when="${when}" data-oc-when-region="${index}" ${normalWhen(when, index) ? '' : 'hidden'}` : '';
  return `<div class="oc-field oc-field-switch"${whenAttrs}>
    <div class="oc-switch-row">${inner}<span class="oc-saved" data-oc-saved-for="${escapeHTML(key)}" role="status" hidden>Saved</span></div>
    <div class="oc-field-error" data-oc-error-region="${index}" data-oc-error-key="${escapeHTML(key)}" ${error ? '' : 'hidden'}>${error ? escapeHTML(error) : ''}</div>
  </div>`;
}

function normalTextField(index, key, label, placeholder = '') {
  const field = normalFieldByKey(index, key);
  if (!field) return '';
  const id = `oc-setting-${index}-${key}`;
  const extra = placeholder ? `placeholder="${escapeHTML(placeholder)}"` : '';
  const inner = `<input ${normalControlAttrs(index, field, id)} type="text" maxlength="${field.maxLength}" value="${escapeHTML(normalFieldValue(index, key))}" ${extra}>`;
  return normalFieldShell(index, key, '', `<label for="${id}" class="oc-field-label"><span>${escapeHTML(label)}</span><span class="oc-saved" data-oc-saved-for="${escapeHTML(key)}" role="status" hidden>Saved</span></label>${inner}`);
}

function normalNumberField(index, key, label, when = '') {
  const field = normalFieldByKey(index, key);
  if (!field) return '';
  const id = `oc-setting-${index}-${key}`;
  const min = (field.minimum === null || field.minimum === undefined) ? '' : ` min="${field.minimum}"`;
  const max = (field.maximum === null || field.maximum === undefined) ? '' : ` max="${field.maximum}"`;
  const inner = `<label for="${id}" class="oc-field-label"><span>${escapeHTML(label)}</span><span class="oc-saved" data-oc-saved-for="${escapeHTML(key)}" role="status" hidden>Saved</span></label>
    <input ${normalControlAttrs(index, field, id)} type="number" step="any"${min}${max} value="${escapeHTML(normalFieldValue(index, key))}">`;
  return normalFieldShell(index, key, '', inner, when);
}

function normalControlAttrs(index, field, id) {
  return `id="${escapeHTML(id)}" data-oc-setting data-setting-region="${index}" data-setting-key="${escapeHTML(field.key)}" data-setting-type="${field.type}"`;
}

// A row of picture cards: a Clock style or a Weather style.
function normalCardsHTML(index, key, kind, label, choices, hiddenFor = () => false) {
  const current = normalFieldValue(index, key);
  return `<div class="oc-template-grid" role="group" aria-label="${escapeHTML(label)}">
    ${choices.map(choice => `<button class="oc-template" type="button" data-oc-card data-card-key="${escapeHTML(key)}" data-card-value="${escapeHTML(choice)}" aria-pressed="${choice === current}">
      ${normalTemplateThumbHTML(kind, choice)}
      <span>${escapeHTML(choice)}</span>
    </button>`).join('')}
  </div>`;
}

// --- Visibility rules ----------------------------------------------------------
function normalMetricList(index) {
  return String(normalFieldValue(index, 'metrics')).split(',').map(part => part.trim()).filter(Boolean);
}

function normalWhen(name, index) {
  if (name === 'cycle') return !!normalFieldValue(index, 'cycle');
  if (name === 'default-weather') return ['Default', 'Automatic'].includes(normalFieldValue(index, 'template'));
  if (name === 'austin') return NORMAL_AUSTIN_STYLES.includes(normalFieldValue(index, 'template'));
  if (name === 'paged') {
    const setting = String(normalFieldValue(index, 'perPage'));
    const perPage = setting === 'auto' ? (scene.layout === 'full' ? 5 : 4) : Number(setting);
    return normalMetricList(index).filter(name => NORMAL_SYSTEM_METRICS.some(item => item[0] === name)).length > perPage;
  }
  return true;
}

function patchNormalVisibility() {
  document.querySelectorAll('[data-oc-when]').forEach(el => {
    el.hidden = !normalWhen(el.dataset.ocWhen, Number(el.dataset.ocWhenRegion));
  });
}

// Pressed and checked states follow the scene, so every choice shows its
// current value after an edit, an Undo or another client's change.
function patchNormalSelections() {
  if (normalMetricsSent && normalFieldValue(normalMetricsSent.region, 'metrics') === normalMetricsSent.value) normalMetricsSent = null;
  const index = normalSelectedIndex();
  const region = index === null ? null : scene.regions[index];
  document.querySelectorAll('[data-oc-choice]').forEach(el => {
    const value = normalFieldValue(Number(el.dataset.settingRegion), el.dataset.settingKey);
    el.setAttribute('aria-pressed', String(normalChoicePressed(el.dataset.settingKey, el.dataset.value, value)));
  });
  document.querySelectorAll('[data-oc-switch]').forEach(el => {
    el.setAttribute('aria-checked', String(!!normalFieldValue(Number(el.dataset.settingRegion), el.dataset.settingKey)));
  });
  document.querySelectorAll('[data-oc-card]').forEach(el => {
    el.setAttribute('aria-pressed', String(normalFieldValue(index, el.dataset.cardKey) === el.dataset.cardValue));
  });
  document.querySelectorAll('[data-oc-metric]').forEach(el => {
    el.setAttribute('aria-pressed', String(normalMetricList(index).includes(el.dataset.ocMetric)));
  });
  if (region) {
    document.querySelectorAll('[data-oc-fit]').forEach(el => el.setAttribute('aria-pressed', String(region.sizeMode === el.dataset.ocFit)));
  }
  patchNormalVisibility();
}

function normalFlashSaved(key) {
  document.querySelectorAll(`[data-oc-saved-for="${CSS.escape(key)}"]`).forEach(el => { el.hidden = false; });
  clearTimeout(normalSavedTimers[key]);
  normalSavedTimers[key] = setTimeout(() => {
    document.querySelectorAll(`[data-oc-saved-for="${CSS.escape(key)}"]`).forEach(el => { el.hidden = true; });
  }, NORMAL_SAVED_MS);
}

// --- Panels --------------------------------------------------------------------
function normalClockPanel(index) {
  const styles = normalFieldByKey(index, 'style');
  return `<div class="oc-fields oc-clock-fields">
    ${normalChoiceField(index, 'format', 'Hours', [{ value: '12h', label: '12-hour' }, { value: '24h', label: '24-hour' }])}
    ${normalChoiceField(index, 'size', 'Size', NORMAL_CLOCK_SIZES, 'number')}
    ${normalSwitchField(index, 'showSeconds', 'Seconds')}
    ${normalSwitchField(index, 'showDate', 'Date')}
    ${normalTextField(index, 'label', 'Title', 'Optional')}
    ${normalFieldShell(index, 'style', 'Style', normalCardsHTML(index, 'style', 'clock', 'Clock style', styles ? styles.choices : []))
      .replace('class="oc-field"', 'class="oc-field oc-wide"')}
  </div>`;
}

function normalWeatherLocationHTML() {
  const weather = typeof sourceSettings === 'object' && sourceSettings ? sourceSettings.weather : null;
  if (!weather) {
    return typeof sourceSettingsFailed !== 'undefined' && sourceSettingsFailed
      ? '<span class="oc-note">Place unavailable.</span><button type="button" data-oc-weather-location>Set your location</button>'
      : '<span class="oc-note" role="status">Checking your location…</span>';
  }
  if (!weather.configured) {
    return '<button type="button" class="oc-primary oc-large" data-oc-weather-location>Set your location</button>';
  }
  return `<span class="oc-place"><span class="oc-note">Place</span> <strong>${escapeHTML(weather.place || weather.location)}</strong></span>
    <button type="button" class="oc-link" data-oc-weather-location>Change</button>`;
}

function patchNormalWeatherLocation() {
  const slot = document.querySelector('[data-oc-weather-slot]');
  if (!slot) return;
  const html = normalWeatherLocationHTML();
  if (slot.__oc !== html) { slot.innerHTML = html; slot.__oc = html; }
  if (!sourceSettings && !sourceSettingsPending && !sourceSettingsFailed) loadSourceSettings();
}

function normalWeatherPanel(index) {
  const templates = normalFieldByKey(index, 'template');
  const scenery = normalFieldByKey(index, 'scenery');
  const motion = normalFieldByKey(index, 'animation');
  return `<div class="oc-fields">
    <div class="oc-field oc-wide oc-location" data-oc-weather-slot>${normalWeatherLocationHTML()}</div>
    ${normalFieldShell(index, 'template', 'Style', normalCardsHTML(index, 'template', 'weather', 'Weather style', templates ? templates.choices : [])).replace('class="oc-field"', 'class="oc-field oc-wide"')}
    ${scenery ? normalChoiceField(index, 'scenery', 'Austin scenery', scenery.choices.map(value => ({ value, label: value })), 'string', 'austin').replace('class="oc-field"', 'class="oc-field oc-wide"') : ''}
    ${motion ? normalChoiceField(index, 'animation', 'Motion', motion.choices.map(value => ({ value, label: value })), 'string', 'default-weather') : ''}
    ${normalSwitchField(index, 'animateCurrentIcon', 'Animate today’s icon')}
    ${normalSwitchField(index, 'showWind', 'Wind')}
    ${normalTextField(index, 'label', 'Title', 'Optional')}
    ${normalFallbackHTML(index, scene.regions[index])}
  </div>`;
}

function normalSystemHealthPanel(index) {
  const shown = normalMetricList(index);
  const metrics = `<div class="oc-seg" role="group" aria-label="Metrics">${NORMAL_SYSTEM_METRICS.map(([key, label]) => `<button type="button" data-oc-metric="${key}" data-setting-region="${index}" aria-pressed="${shown.includes(key)}">${label}</button>`).join('')}</div>`;
  return `<div class="oc-fields">
    ${normalFieldShell(index, 'metrics', 'Metrics', metrics).replace('class="oc-field"', 'class="oc-field oc-wide"')}
    ${normalChoiceField(index, 'perPage', 'Tiles per page', ['auto', '1', '2', '3', '4', '5'].map(value => ({ value, label: value === 'auto' ? 'Auto' : value })))}
    ${normalNumberField(index, 'pageSeconds', 'Seconds per page', 'paged')}
  </div>`;
}

function normalTimerPanel(index) {
  const minutes = normalFieldValue(index, 'minutes');
  const quick = NORMAL_TIMER_QUICK.map(value => ({ value, label: String(value) }));
  const minutesInner = `<div class="oc-minutes">${normalChoiceButtonsHTML(index, 'minutes', 'Quick minutes', quick, 'number')}
    <label class="oc-visually-hidden" for="oc-setting-${index}-minutes">Custom minutes</label>
    <input ${normalControlAttrs(index, normalFieldByKey(index, 'minutes'), `oc-setting-${index}-minutes`)} type="number" step="any" min="0.1" max="1440" value="${escapeHTML(minutes)}" aria-label="Custom minutes">
    ${normalTimerControlsHTML(index)}</div>`;
  return `<div class="oc-fields">
    ${normalFieldShell(index, 'minutes', 'Minutes', minutesInner).replace('class="oc-field"', 'class="oc-field oc-wide"')}
    ${normalChoiceField(index, 'cycle', 'Mode', [{ value: false, label: 'Single' }, { value: true, label: 'Work and rest' }], 'boolean').replace('class="oc-field"', 'class="oc-field oc-wide"')}
    ${normalNumberField(index, 'breakMinutes', 'Break minutes', 'cycle')}
    ${normalNumberField(index, 'rounds', 'Rounds', 'cycle')}
    ${normalSwitchField(index, 'autoStart', 'Start next phase automatically', 'cycle')}
    ${normalSwitchField(index, 'toast', 'Notify when done')}
    ${normalTextField(index, 'label', 'Title', 'Optional')}
  </div>`;
}

function normalTimerControlsHTML(index) {
  const states = timerButtonStates(index);
  const known = !!timers[String(index)];
  const button = (action, label, disabled) => `<button type="button" data-oc-timer="${action}" data-oc-timer-region="${index}" ${disabled ? 'disabled' : ''}>${label}</button>`;
  return `<div class="oc-timer-actions" role="group" aria-label="Timer controls">
    ${button('start', 'Start', states.timerStart)}
    ${button('pause', 'Pause', states.timerPause)}
    ${button('reset', 'Reset', states.timerReset)}
  </div>${known ? '' : '<p class="oc-note">Start, Pause and Reset work once this timer is saved. A valid change saves automatically.</p>'}`;
}

function normalPhotoPanel(index) {
  const region = scene.regions[index];
  const photos = `<div class="oc-photo-picker" role="group" aria-label="Photo">
    ${samplePhotos.map((photo, n) => `<button type="button" data-oc-photo-index="${n}"
      aria-pressed="${region.photoIndex === n}" aria-label="${escapeHTML(photo.label)}">
      <img src="/${escapeHTML(photo.file)}" alt="" loading="lazy" draggable="false">
      <span>${escapeHTML(photo.label)}</span>
    </button>`).join('') || '<p>Sample photos unavailable.</p>'}
  </div>`;
  const size = `<div class="oc-seg" role="group" aria-label="Photo size">
    ${SIZE_MODES.map(mode => `<button type="button" data-oc-fit="${mode}" data-oc-fit-region="${index}" aria-pressed="${region.sizeMode === mode}">${NORMAL_FIT_LABELS[mode]}</button>`).join('')}
  </div>`;
  const shell = (key, label, inner) => normalFieldShell(index, key, label, inner).replace('class="oc-field"', 'class="oc-field oc-wide"');
  return `<div class="oc-fields">
    ${shell('photoIndex', 'Photo', photos)}
    ${shell('sizeMode', 'Size', size)}
  </div>`;
}
