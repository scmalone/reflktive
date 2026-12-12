// normal-shell.js: Normal (Open canvas) editor: state, Debug switch, shell, canvas, shelf and patching.
// Shared scope with the other editor files; see README.md.

// --- Open canvas normal workspace (concept C) -----------------------------
// Debug is a browser-local preference. Normal mode owns its own DOM and
// commits through `normalCommit`; Debug renders the legacy shell unchanged.
const NORMAL_DEBUG_KEY = 'thermalright.studio.debug';
let debugMode = false;
try { debugMode = localStorage.getItem(NORMAL_DEBUG_KEY) === '1'; } catch (err) { debugMode = false; }
let normalShellKeyValue = null;
let normalSceneSig = null;
let normalPanel = null;              // 'layout' | 'chooser' | null
let normalChooserQuery = '';

let normalChooserTarget = null;      // explicit placement requested by the caller
let normalPlacement = null;          // { kind } when Left/Right must be chosen
let normalFullKeep = null;           // 'choose' while Full asks Keep left/right
let normalBanner = null;             // { message, action, retry? }
let normalPending = null;            // one field edit awaiting debounce/blur
let normalCommitInFlight = null;
let normalCommitQueue = [];
let normalRevision = 0;
let normalHistory = { canUndo: false, length: 0, limit: 20 };
let normalStatus = { pending: false };
let normalFieldErrors = new Map();
let normalGestureSeq = 0;
let normalRangeLast = 0;
let normalRangeTimer = null;
let normalAfterCommit = null;
let normalPendingDebugToggle = false;
let normalRetry = null;
let normalReconciled = true;
let normalReturnFocusSelector = null;
let debugExitPending = null;      // 'save' | 'discard' while leaving Debug
let normalShelfSrc = {};
let normalShelfPending = {};
let normalTemplateSrc = {};
let normalTemplatePending = {};
let normalLastFrameAt = null;
const NORMAL_SETTING_DEBOUNCE_MS = 300;
const NORMAL_RANGE_COMMIT_MS = 100;
const NORMAL_EVERYDAY = ['weather', 'clock', 'timer', 'photo', 'news', 'sports_scores', 'sessions', 'ai_usage', 'system_health'];
const NORMAL_SHELF = [
  { kind: 'weather', label: 'Weather', hint: 'Conditions' },
  { kind: 'clock', label: 'Clock', hint: 'Time and date' },
  { kind: 'timer', label: 'Timer', hint: 'Countdown' },
  { kind: 'photo', label: 'Photo', hint: 'Bundled pictures' },
  { kind: 'system_health', label: 'System health', hint: 'Machine status' },
];
// --- Open canvas normal workspace -----------------------------------------
// The normal shell is built from the same server scene, display, timer and
// device facts as the legacy Console. It never keeps a second draft: every
// valid change goes through `normalCommit` and the accepted broadcast is the
// only source of truth.

function persistDebugPreference(value) {
  try { localStorage.setItem(NORMAL_DEBUG_KEY, value ? '1' : '0'); } catch (err) { /* local only */ }
}

function setDebugMode(next, remember = true) {
  if (next === debugMode) return;
  if (next) {
    const flushed = normalFlushPending();
    if (flushed === 'offline') {
      normalBanner = { message: 'Reconnecting to Studio. Open Advanced when the connection returns.', action: 'dismiss' };
      patchNormalBanner();
      return;
    }
    if (flushed === 'sent' || normalCommitInFlight) {
      normalPendingDebugToggle = remember ? 'remember' : 'temporary';
      normalBanner = { message: 'Finishing the current update before opening Advanced…', action: 'none' };
      patchNormalBanner();
      return;
    }
    if (flushed === 'invalid') normalCancelPending();
    debugMode = true;
    if (remember) persistDebugPreference(true);
    normalPanel = null;
    normalPlacement = null;
    normalFullKeep = null;
    normalShellKeyValue = null;
    render();
    return;
  }
  if (dirty) {
    document.getElementById('debugSwitch').checked = true;
    if (!debugExitPending) showDebugExitDialog();
    return;
  }
  debugMode = false;
  persistDebugPreference(false);
  normalShellKeyValue = null;
  render();
}

function showDebugExitDialog(error = '') {
  if (document.getElementById('debugExitDialog')) return;
  const dialog = document.createElement('div');
  dialog.id = 'debugExitDialog';
  dialog.setAttribute('role', 'alertdialog');
  dialog.setAttribute('aria-label', 'Unsaved Advanced changes');
  dialog.setAttribute('aria-modal', 'true');
  dialog.style.cssText = 'position:fixed;inset:0;z-index:200;display:flex;align-items:center;justify-content:center;background:rgba(32,41,56,.45);padding:24px;font:14px/1.45 -apple-system,sans-serif;color:#202938';
  dialog.innerHTML = `<div style="width:min(480px,100%);padding:20px;border-radius:12px;background:#fff;box-shadow:0 24px 64px rgba(32,41,56,.3)">
    <h2 style="margin:0 0 8px;font-size:18px">Unsaved Advanced changes</h2>
    <p style="margin:0 0 16px;color:#596779">Save these changes before returning to the normal workspace, or discard them. Stay keeps the draft open.</p>
    <p id="debugExitError" role="alert"${error ? '' : ' hidden'}>${escapeHTML(error)}</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end">
      <button type="button" id="debugExitStay" style="min-height:40px;padding:0 14px;border:1px solid #D6DFE7;border-radius:8px;background:#fff">Stay</button>
      <button type="button" id="debugExitDiscard" style="min-height:40px;padding:0 14px;border:1px solid #D6DFE7;border-radius:8px;background:#fff">Discard and return</button>
      <button type="button" id="debugExitSave" style="min-height:40px;padding:0 14px;border:1px solid #6754C7;border-radius:8px;background:#6754C7;color:#fff">Save and return</button>
    </div>
  </div>`;
  document.body.appendChild(dialog);
  const stay = () => {
    dialog.remove();
    document.getElementById('debugSwitch')?.focus();
  };
  const leave = type => {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      const message = document.getElementById('debugExitError');
      message.textContent = 'Studio is disconnected. Try again when it reconnects.';
      message.hidden = false;
      return;
    }
    dialog.remove();
    debugExitPending = type;
    sendOp({ type });
  };
  document.getElementById('debugExitStay').onclick = stay;
  dialog.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    stay();
  });
  document.getElementById('debugExitSave').onclick = () => leave('saveScene');
  document.getElementById('debugExitDiscard').onclick = () => leave('discardScene');
  document.getElementById('debugExitStay').focus();
}

function normalStatusModel() {
  if (editsPaused()) {
    return { state: 'error', text: 'Reconnecting', detail: 'Changes are paused until Studio answers.' };
  }
  if (normalCommitInFlight || normalStatus.pending) {
    return { state: 'pending', text: 'Updating', detail: 'Saving the change…' };
  }
  if (videoOutputActive()) {
    return { state: 'warning', text: 'Displaying video', detail: 'Stop video to return control to Studio.' };
  }
  if (agentNoticeShowing()) {
    return { state: 'warning', text: 'Displaying alert', detail: 'The alert has control of the LCD.' };
  }
  const state = device.state || 'unknown';
  const ack = device.last_acknowledged_at_epoch;
  const age = ack ? ackAgeSeconds(ack) : null;
  const fresh = typeof age === 'number' && age <= ACK_FRESH_SECONDS;
  if (state === 'connected') {
    return fresh
      ? { state: 'connected', text: 'Display connected', detail: `Frame acknowledged ${age}s ago.` }
      : { state: 'pending', text: 'Display connected', detail: 'Waiting for a frame acknowledgment.' };
  }
  if (state === 'preview-only') {
    return { state: 'warning', text: 'Preview only', detail: 'Edits save automatically.' };
  }
  if (state === 'connecting') {
    return { state: 'pending', text: 'Connecting to display', detail: device.message || 'Waiting for the first frame acknowledgment.' };
  }
  if (state === 'retrying') {
    return { state: 'error', text: 'Retrying display connection', detail: device.message || 'The latest scene will be sent after reconnecting.' };
  }
  if (state === 'error') {
    return { state: 'error', text: 'Display disconnected', detail: device.message || 'Delivery unknown.' };
  }
  return { state: 'warning', text: 'Display status unknown', detail: 'Preview only.' };
}

function normalStatusHTML() {
  const model = normalStatusModel();
  return `<div class="oc-status" role="status" aria-live="polite">
    <span class="oc-dot" data-state="${escapeHTML(model.state)}"></span>
    <span><strong id="ocStatusText">${escapeHTML(model.text)}</strong> <span id="ocStatusDetail">${escapeHTML(model.detail)}</span></span>
  </div>`;
}

function normalSelectedIndex() {
  if (!scene || scene.layout === 'empty') return null;
  if (scene.layout === 'full') return 0;
  if (selectedRegion === 0 || selectedRegion === 1) return selectedRegion;
  if (scene.regions[0] && !scene.regions[1]) return 0;
  if (scene.regions[1] && !scene.regions[0]) return 1;
  return 0;
}

function normalRegionLabel(index) {
  if (!scene) return '';
  if (scene.layout === 'full') return 'Full display';
  return index === 0 ? 'Left half' : 'Right half';
}

function normalShellSignature() {
  return JSON.stringify([
    scene.layout,
    normalSelectedIndex(),
    normalPanel,
    normalChooserTarget,
    normalPlacement ? normalPlacement.kind : null,
    normalFullKeep,
    sceneSlots.selected,
    sceneSlots.active,
    sceneSlots.saved,
    normalHistory.canUndo,
    !!widgetSpecs,
    specsFailed,
    scene.regions.map(region => region ? region.widget : null),
  ]);
}

function normalFocusDescriptor() {
  const el = document.activeElement;
  if (!el || !el.closest || !el.closest('#app')) return null;
  if (el.id) return `#${CSS.escape(el.id)}`;
  if (el.dataset && el.dataset.settingKey) {
    return `[data-oc-setting][data-setting-region="${el.dataset.settingRegion}"][data-setting-key="${CSS.escape(el.dataset.settingKey)}"]`;
  }
  if (el.dataset && el.dataset.cardValue) return `[data-oc-card][data-card-value="${CSS.escape(el.dataset.cardValue)}"]`;
  if (el.dataset && el.dataset.ocChoice !== undefined) return `[data-oc-choice][data-setting-key="${CSS.escape(el.dataset.settingKey)}"][data-value="${CSS.escape(el.dataset.value)}"]`;
  if (el.dataset && el.dataset.ocPlace) return `[data-oc-place="${CSS.escape(el.dataset.ocPlace)}"]`;
  if (el.dataset && el.dataset.ocPick) return `[data-oc-pick="${CSS.escape(el.dataset.ocPick)}"]`;
  return null;
}

function restoreNormalFocus(descriptor) {
  if (!descriptor) return;
  const el = document.querySelector(descriptor);
  if (el && !el.disabled) el.focus();
}

function renderNormal() {
  const app = document.getElementById('app');
  if (!app || !scene) return;
  // A websocket message can be the first thing that has a scene, so normal
  // mode must establish its stylesheet and body state here too, not only in
  // the render() wrapper.
  document.body.dataset.ui = 'normal';
  const normalCss = document.getElementById('normal-css');
  const consoleCss = document.getElementById('console-css');
  if (normalCss) normalCss.disabled = false;
  if (consoleCss) consoleCss.disabled = true;
  const key = normalShellSignature();
  const hasShell = !!document.querySelector('.open-canvas');
  if (!hasShell || key !== normalShellKeyValue) {
    const focus = normalFocusDescriptor();
    app.innerHTML = normalShellHTML();
    normalShellKeyValue = key;
    wireNormal();
    restoreNormalFocus(focus);
  }
  patchNormalState();
}

function syncNormalMessage() {
  renderNormal();
}

// The Scene control appears once there is more than one scene to choose
// between (or while an unsaved second scene is selected); a fresh install
// shows none. More > New scene opens the next empty slot.
function normalSavedCount() {
  return (sceneSlots.saved || []).filter(Boolean).length;
}

function normalSceneControlShown() {
  const saved = normalSavedCount();
  if (saved > 1) return true;
  return saved === 1 && !(sceneSlots.saved || [])[selectedSlot() - 1];
}

function normalNewSceneSlot() {
  if (normalSceneControlShown() || normalSavedCount() !== 1) return null;
  const index = (sceneSlots.saved || []).findIndex(saved => !saved);
  return index === -1 ? null : index + 1;
}

function normalShellHTML() {
  return `<div class="open-canvas" data-selected="${normalSelectedIndex() === null ? '' : normalSelectedIndex()}">
    <div class="oc-titlebar">
      <h1>Reflktive</h1>
      <div class="oc-titlebar-actions">
      <button type="button" class="oc-sources" data-oc-space="sources">Sources</button>
      <details class="oc-menu">
        <summary>More</summary>
        <div class="oc-menu-list">
          ${normalNewSceneSlot() ? '<button type="button" data-oc-new-scene>New scene</button>' : ''}
          <button type="button" data-oc-space="behavior">Automation</button>
          <label class="oc-debug"><input id="debugSwitch" type="checkbox"> <span>Advanced</span></label>
        </div>
      </details>
      </div>
    </div>
    ${normalBannerHTML()}
    <div class="oc-toolbar">
      <div class="oc-actions">
        ${normalSceneControlShown() ? `<label class="oc-scene" for="ocScene"><span>Scene</span><select id="ocScene">
          ${[1, 2, 3, 4].map(slot => `<option value="${slot}" ${slot === selectedSlot() ? 'selected' : ''}>${escapeHTML(sceneName(slot))}${sceneSlots.saved?.[slot - 1] ? '' : ' (empty)'}</option>`).join('')}
        </select></label>` : ''}
        <div class="oc-layout-buttons" role="group" aria-label="Layout">
          <button type="button" id="ocLayoutFull" data-oc-layout-full aria-pressed="${scene.layout === 'full'}">Full</button>
          <button type="button" id="ocLayoutSplit" data-oc-layout-split aria-pressed="${scene.layout === 'split'}">Split</button>
        </div>
        ${scene.layout === 'split' ? `<label class="oc-divider" for="ocSplitPercent"><span>Divider <span id="ocSplitLabel">${Number(scene.split.percent) || 50}%</span></span><input id="ocSplitPercent" data-oc-split-percent type="range" min="20" max="80" step="1" value="${Number(scene.split.percent) || 50}"></label>` : ''}
        <button id="ocAddWidget" type="button" class="oc-primary" aria-haspopup="dialog">Add widget</button>
        <button id="ocUndo" type="button" ${normalHistory.canUndo ? '' : 'disabled'} title="${normalHistory.canUndo ? 'Undo the last change' : 'Nothing to undo'}">Undo</button>
        <button type="button" data-oc-markup title="Draw on the preview and save it to the feedback inbox">Mark up</button>
      </div>
      <div class="oc-display">
        <div class="oc-output"><span>On display</span><strong id="ocOutputScene"></strong><small id="ocOutputMode"></small></div>
      </div>
    </div>
    <div class="oc-popover-root">${normalFullKeep === 'choose' ? normalLayoutHTML() : ''}</div>
    ${normalStatusHTML()}
    ${normalCanvasHTML()}
    ${normalSelectedHTML()}
    ${scene.layout === 'empty' ? normalShelfHTML() : ''}
    ${normalPanel === 'chooser' ? normalChooserHTML() : ''}
  </div>`;
}

function patchNormalOutput() {
  const slot = displayedSlot();
  const sceneNameEl = document.getElementById('ocOutputScene');
  const modeEl = document.getElementById('ocOutputMode');
  if (!sceneNameEl || !modeEl) return;
  const output = videoOutputActive() ? 'Video' : agentNoticeShowing() ? 'Alert' : slot ? sceneName(slot) : 'No scene';
  sceneNameEl.textContent = device.state === 'connected' ? `${output} (target)` : 'No LCD';
  modeEl.textContent = displayInfo.override ? 'Pinned in Advanced'
    : displayInfo.tier === 'rule-match' ? 'Automation rule'
    : sceneSlots.active !== selectedSlot() ? 'Saved LCD scene' : 'Follows selected scene';
}

function normalCanvasNoticeHTML() {
  if (videoOutputActive()) {
    return `<div class="oc-canvas-notice" role="status"><span>Video playback active</span><button id="ocStopVideo" type="button">Stop video</button></div>`;
  }
  if (agentNoticeShowing()) {
    return `<div class="oc-canvas-notice" role="status"><span>Alert active</span></div>`;
  }
  if (displayInfo.last_render_error) {
    return `<div class="oc-canvas-notice" role="status"><span>Preview update failed · The last frame is still shown</span></div>`;
  }
  return '';
}

function normalCanvasHTML() {
  const selected = normalSelectedIndex();
  let regions;
  if (scene.layout === 'empty') {
    regions = `<button class="oc-region oc-region-full oc-region-empty oc-add-card" type="button" data-oc-add="center"><span class="oc-add-plus" aria-hidden="true">+</span><strong>Add widget</strong><small>Choose what the display shows</small></button>`;
  } else if (scene.layout === 'full') {
    regions = `<button class="oc-region oc-region-full" type="button" draggable="true" data-oc-region="0" aria-pressed="${selected === 0}" aria-label="Select the widget on the display"></button>`;
  } else {
    const cell = index => {
      const region = scene.regions[index];
      const classes = `oc-region ${index === 0 ? 'oc-region-left' : 'oc-region-right'}${region ? '' : ' oc-region-empty'}`;
      const label = region ? `Select ${labelFor(region.widget)} in the ${index === 0 ? 'left' : 'right'} region` : `Add a widget to the ${index === 0 ? 'left' : 'right'} region`;
      return `<button class="${classes}" type="button" draggable="${!!region}" data-oc-region="${index}" aria-pressed="${selected === index}" aria-label="${escapeHTML(label)}">${region ? '' : 'Add widget'}</button>`;
    };
    regions = `${cell(0)}${cell(1)}`;
  }
  return `<section class="oc-canvas-card" style="--oc-split:${Number(scene.split.percent) || 50}%" aria-label="Display preview">
    <div class="oc-preview-wrap">
      <img id="preview" alt="Selected scene preview" draggable="false">
      <p id="ocPreviewStatus" role="status" hidden></p>
      <div class="oc-region-layer">${regions}<span class="oc-drop-target" aria-hidden="true" hidden></span></div>
      <div id="ocCanvasNotice">${normalCanvasNoticeHTML()}</div>
    </div>
  </section>`;
}

function normalShelfHTML() {
  return `<nav class="oc-shelf" aria-label="Widget shelf">
    ${NORMAL_SHELF.map(item => `<button class="oc-shelf-card" type="button" draggable="true" data-oc-shelf-kind="${item.kind}" aria-label="Add or replace with ${escapeHTML(item.label)}">
      ${normalShelfThumbHTML(item.kind)}
      <span><strong>${escapeHTML(item.label)}</strong><small>${escapeHTML(item.hint)}</small></span>
    </button>`).join('')}
  </nav>`;
}

function normalShelfThumbHTML(kind) {
  const src = normalShelfSrc[kind];
  if (src && src !== 'failed') return `<img draggable="false" data-oc-shelf-thumb="${kind}" src="${src}" alt="">`;
  return `<span class="oc-thumb-fallback" data-oc-shelf-thumb="${kind}" aria-hidden="true"></span>`;
}

function normalSelectedHTML() {
  const index = normalSelectedIndex();
  if (index === null) {
    return '';
  }
  const region = scene.regions[index];
  if (!region) {
    return `<section class="oc-selected" aria-label="Selected region">
      <div class="oc-selected-head"><div class="oc-selected-title"><h2>Empty region</h2><span>${escapeHTML(normalRegionLabel(index))}</span></div></div>
      <div class="oc-empty"><span>This region has no widget.</span><button type="button" class="oc-primary" data-oc-add="${index === 0 ? 'left' : 'right'}">Add widget</button></div>
    </section>`;
  }
  const spec = widgetSpecs ? widgetSpecs[region.widget] : null;
  const body = normalSelectedBody(index, region, spec);
  return `<section class="oc-selected" aria-label="Selected widget">
    <div class="oc-selected-head">
      <div class="oc-selected-title"><h2>${escapeHTML(labelFor(region.widget))}</h2><span>${escapeHTML(normalRegionLabel(index))}</span></div>
      <div class="oc-selected-actions">
        <button type="button" data-oc-replace="${index}">Change widget</button>
        <button type="button" data-oc-remove="${index}">Remove</button>
      </div>
    </div>
    ${body}
  </section>`;
}

function normalSelectedBody(index, region, spec) {
  if (!spec && !widgetSpecs) {
    return `<div class="oc-loading" role="status">Loading widget settings…</div>`;
  }
  if (specsFailed) {
    return `<div class="oc-note" role="status">Widget settings are unavailable. The widget still renders and commits through the display path.</div>`;
  }
  if (region.widget === 'weather') return normalWeatherPanel(index);
  if (region.widget === 'clock') return normalClockPanel(index);
  if (region.widget === 'timer') return normalTimerPanel(index);
  if (region.widget === 'photo') return normalPhotoPanel(index);
  if (region.widget === 'system_health') return normalSystemHealthPanel(index);
  return normalGenericPanel(index, region, spec);
}

function normalTemplateThumbHTML(kind, name) {
  const src = normalTemplateSrc[`${kind}|${name}`];
  if (src && src !== 'failed') return `<img data-oc-template-thumb="${escapeHTML(name)}" data-oc-thumb-kind="${kind}" src="${src}" alt="">`;
  return `<span class="oc-thumb-fallback" data-oc-template-thumb="${escapeHTML(name)}" data-oc-thumb-kind="${kind}" aria-hidden="true"></span>`;
}

function patchNormalState() {
  patchPreview();
  patchNormalStatus();
  patchNormalConnection();
  patchNormalFields();
  patchNormalTimerControls();
  patchNormalThumbs();
  patchNormalBanner();
  patchNormalSplit();
  const picker = document.getElementById('ocScene');
  if (picker) picker.value = selectedSlot();
  document.querySelectorAll('[data-oc-photo-index]').forEach(button => {
    const region = scene.regions[normalSelectedIndex()];
    button.setAttribute('aria-pressed', String(region?.photoIndex === Number(button.dataset.ocPhotoIndex)));
  });
  patchNormalSelections();
  patchNormalWeatherLocation();
  patchNormalCanvasNotice();
  const undo = document.getElementById('ocUndo');
  if (undo) undo.disabled = !normalHistory.canUndo || editsPaused();
}

function patchNormalCanvasNotice() {
  const slot = document.getElementById('ocCanvasNotice');
  if (!slot) return;
  const html = normalCanvasNoticeHTML();
  if (slot.__oc !== html) { slot.innerHTML = html; slot.__oc = html; }
}

function patchNormalStatus() {
  const model = normalStatusModel();
  const dot = document.querySelector('.oc-status .oc-dot');
  if (dot) dot.dataset.state = model.state;
  const text = document.getElementById('ocStatusText');
  if (text) text.textContent = model.text;
  const detail = document.getElementById('ocStatusDetail');
  if (detail) detail.textContent = model.detail;
}

function patchNormalConnection() {
  const root = document.querySelector('.open-canvas');
  if (!root) return;
  const paused = editsPaused();
  root.classList.toggle('oc-offline', paused);
  root.querySelectorAll('button, input, select, textarea').forEach(el => {
    if (el.id === 'debugSwitch') return;
    if (paused) {
      if (el.dataset.ocWasDisabled === undefined) el.dataset.ocWasDisabled = el.disabled ? '1' : '0';
      el.disabled = true;
    } else if (el.dataset.ocWasDisabled !== undefined) {
      el.disabled = el.dataset.ocWasDisabled === '1';
      delete el.dataset.ocWasDisabled;
    }
  });
  patchNormalOutput();
  patchNormalStatus();
}

function patchNormalBanner() {
  const el = document.getElementById('ocBanner');
  if (!el) return;
  el.outerHTML = normalBannerHTML();
}

function patchNormalTimerControls() {
  const group = document.querySelector('.oc-timer-actions');
  if (!group) return;
  const first = group.querySelector('[data-oc-timer-region]');
  if (!first) return;
  const index = Number(first.dataset.ocTimerRegion);
  const states = timerButtonStates(index);
  group.querySelectorAll('[data-oc-timer]').forEach(button => {
    const key = { start: 'timerStart', pause: 'timerPause', reset: 'timerReset' }[button.dataset.ocTimer];
    if (key) button.disabled = states[key];
  });
}

function patchNormalFields() {
  const retryEl = normalRetry && normalRetry.meta && normalRetry.meta.setting
    ? normalRetry.meta.setting.el : null;
  const retrySetting = normalRetry && normalRetry.meta ? normalRetry.meta.setting : null;
  const retryValue = normalRetry && normalRetry.payload && normalRetry.payload.op
    ? normalRetry.payload.op.value : undefined;
  const inFlightEl = normalCommitInFlight && normalCommitInFlight.meta && normalCommitInFlight.meta.setting
    ? normalCommitInFlight.meta.setting.el : null;
  document.querySelectorAll('[data-oc-setting]').forEach(el => {
    if (el === document.activeElement || el === retryEl || el === inFlightEl) return;
    const region = Number(el.dataset.settingRegion);
    const key = el.dataset.settingKey;
    // A rejected edit stays visible across a Debug round trip so Retry can
    // apply it after the conflict is resolved.
    if (retrySetting && retryValue !== undefined
        && retrySetting.region === region && retrySetting.key === key) {
      if (el.type === 'checkbox') el.checked = !!retryValue;
      else if (String(el.value) !== String(retryValue)) el.value = String(retryValue);
      return;
    }
    const value = normalFieldValue(region, key);
    if (el.type === 'checkbox') el.checked = !!value;
    else if (String(el.value) !== String(value)) el.value = String(value);
  });
}

function patchNormalSplit() {
  const card = document.querySelector('.oc-canvas-card');
  if (card) card.style.setProperty('--oc-split', `${Number(scene.split.percent) || 50}%`);
  const range = document.getElementById('ocSplitPercent');
  if (range && range !== document.activeElement) range.value = String(Number(scene.split.percent) || 50);
  const label = document.getElementById('ocSplitLabel');
  if (label) label.textContent = `${Number(scene.split.percent) || 50}%`;
}

function patchNormalThumbs() {
  document.querySelectorAll('[data-oc-shelf-thumb]').forEach(el => {
    const kind = el.dataset.ocShelfThumb;
    const src = normalShelfSrc[kind];
    if (src && src !== 'failed') {
      if (el.tagName !== 'IMG') {
        const img = document.createElement('img');
        img.dataset.ocShelfThumb = kind;
        img.draggable = false;
        img.alt = '';
        img.src = src;
        el.replaceWith(img);
      } else if (el.src !== src) el.src = src;
    } else if (!src) {
      normalEnsureShelfThumb(kind);
    }
  });
  document.querySelectorAll('[data-oc-template-thumb]').forEach(el => {
    const name = el.dataset.ocTemplateThumb;
    const kind = el.dataset.ocThumbKind;
    const src = normalTemplateSrc[`${kind}|${name}`];
    if (src && src !== 'failed') {
      if (el.tagName !== 'IMG') {
        const img = document.createElement('img');
        img.dataset.ocTemplateThumb = name;
        img.dataset.ocThumbKind = kind;
        img.alt = '';
        img.src = src;
        el.replaceWith(img);
      } else if (el.src !== src) el.src = src;
    } else if (!src) {
      normalEnsureTemplateThumb(kind, name);
    }
  });
}

function normalEnsureShelfThumb(kind) {
  if (normalShelfSrc[kind] || normalShelfPending[kind]) return;
  normalShelfPending[kind] = true;
  fetch(`/normal-widget-thumbnails/${encodeURIComponent(kind)}?quick=true`, { cache: 'no-store' })
    .then(response => { if (!response.ok) throw new Error(`status ${response.status}`); return response.blob(); })
    .then(blob => { normalShelfSrc[kind] = URL.createObjectURL(blob); })
    .catch(() => { normalShelfSrc[kind] = 'failed'; })
    .finally(() => { normalShelfPending[kind] = false; patchNormalThumbs(); });
}

function normalEnsureTemplateThumb(kind, name) {
  const key = `${kind}|${name}`;
  if (normalTemplateSrc[key] || normalTemplatePending[key]) return;
  normalTemplatePending[key] = true;
  fetch(`/normal-widget-thumbnails/${kind}?template=${encodeURIComponent(name)}`, { cache: 'no-store' })
    .then(response => { if (!response.ok) throw new Error(`status ${response.status}`); return response.blob(); })
    .then(blob => { normalTemplateSrc[key] = URL.createObjectURL(blob); })
    .catch(() => { normalTemplateSrc[key] = 'failed'; })
    .finally(() => { normalTemplatePending[key] = false; patchNormalThumbs(); });
}
