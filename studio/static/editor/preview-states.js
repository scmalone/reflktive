// preview-states.js: Preview state: simulated widget examples drawn by the server, never sent to the panel.
// Shared scope with the other editor files; see README.md.

// S11: Preview state. Client-local simulated examples of the selected widget,
// drawn by the server's real renderer from checked-in fixtures. Never part of
// the scene, never broadcast, never on the tick, never sent to the panel.
let previewStates = null;
let previewStatesFailed = false;
let previewStatesPending = false;
const PREVIEW_REFRESH_MS = 500;
const preview = { base: '', fingerprint: '', state: null, phase: 'idle', result: null, error: '', seq: 0, timer: null };
// S11: what is being previewed, or null when nothing may be: Edit mode, the
// Studio space, the Region card, no Add Widget browser.
function previewTarget() {
  if (!scene || mode !== 'edit' || activeSpace !== 'studio' || inspectorScope !== 'region' || browserOpen) return null;
  const i = selectedRegionIndex();
  const r = i !== null ? scene.regions[i] : null;
  if (!r) return null;
  return { base: `${selectedSlot()}:${i}:${r.widget}`, fingerprint: JSON.stringify(r), kind: r.widget, region: i, label: labelFor(r.widget) };
}

function previewReset() {
  preview.seq += 1;
  clearTimeout(preview.timer);
  preview.timer = null;
  preview.state = null;
  preview.phase = 'idle';
  preview.result = null;
  preview.error = '';
}

// State only, no DOM: leaving Edit, switching scene or region, or changing
// the widget drops the simulated content; changing the region's settings
// redraws it so it never shows settings the region no longer has.
function reconcilePreview() {
  const target = previewTarget();
  if (!target) {
    if (preview.state) previewReset();
    preview.base = '';
    return;
  }
  if (target.base !== preview.base) {
    previewReset();
    preview.base = target.base;
    preview.fingerprint = target.fingerprint;
    if (previewStatesFailed) { previewStatesFailed = false; previewStates = null; }
  } else if (!preview.state) {
    preview.fingerprint = target.fingerprint;
  } else if (preview.state && target.fingerprint !== preview.fingerprint) {
    preview.fingerprint = target.fingerprint;
    preview.seq += 1;
    preview.phase = 'loading';
    preview.result = null;
    preview.error = '';
    clearTimeout(preview.timer);
    const state = preview.state;
    preview.timer = setTimeout(() => requestPreviewState(state), PREVIEW_REFRESH_MS);
  }
  if (!previewStates && !previewStatesFailed && !previewStatesPending) loadPreviewStates();
}

function loadPreviewStates() {
  previewStatesPending = true;
  fetch('/editor-preview-states').then(response => {
    if (!response.ok) throw new Error(`status ${response.status}`);
    return response.json();
  }).then(payload => {
    previewStates = payload.states || {};
  }).catch(() => {
    previewStatesFailed = true;
  }).finally(() => {
    previewStatesPending = false;
    patchPreviewState();
  });
}

function requestPreviewState(state) {
  const target = previewTarget();
  if (!target) { previewReset(); return; }
  const seq = ++preview.seq;
  const sentBase = target.base;
  clearTimeout(preview.timer);
  preview.fingerprint = target.fingerprint;
  preview.state = state;
  preview.phase = 'loading';
  preview.result = null;
  preview.error = '';
  patchPreviewState();
  fetch('/editor-preview-state', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ region: target.region, state }),
  }).then(async response => {
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : `status ${response.status}`);
    return body;
  }).then(body => {
    if (seq !== preview.seq) return;
    // The server draws the shared draft. If it moved on before this client
    // heard (another client switched scene or widget), the image is another
    // widget's: refuse to label it as this one.
    const now = previewTarget();
    if (!now || now.base !== sentBase || body.kind !== now.kind || body.region !== now.region) {
      preview.phase = 'error';
      preview.error = 'the draft changed while the example was drawn';
      return;
    }
    preview.phase = 'ok';
    preview.result = body;
  }).catch(error => {
    if (seq !== preview.seq) return;
    preview.phase = 'error';
    preview.error = (error && error.message) || 'request failed';
  }).finally(() => {
    if (seq === preview.seq) patchPreviewState();
  });
}

function previewStateLabel(state) {
  const text = String(state).replace(/_/g, ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function previewStateHTML() {
  const target = previewTarget();
  if (!target) return '';
  const active = preview.base === target.base ? preview : { state: null, phase: 'idle' };
  const head = '<div class="pv-head"><span class="pv-title">Preview state</span><span class="pv-sim">Simulated</span></div>';
  let body;
  if (previewStatesFailed) body = '<p class="pv-note">Preview states could not be loaded.</p>';
  else if (!previewStates) body = '<p class="pv-note">Loading preview states&hellip;</p>';
  else if (!previewStates[target.kind]) {
    body = `<p class="pv-note">No preview states exist for ${escapeHTML(target.label)} yet. Only widgets with checked-in safe examples can be previewed.</p>`;
  } else {
    const buttons = previewStates[target.kind].map(state =>
      `<button type="button" data-preview-state="${escapeHTML(state)}" aria-pressed="${active.state === state}">${escapeHTML(previewStateLabel(state))}</button>`
    ).join('');
    const exit = active.state ? '<button type="button" class="pv-exit" data-preview-exit>Exit preview</button>' : '';
    let result = '';
    if (active.phase === 'loading') result = '<p class="pv-note" role="status">Drawing the example&hellip;</p>';
    else if (active.phase === 'error') {
      result = `<p class="pv-note pv-error" role="alert">Preview unavailable: ${escapeHTML(active.error)}. No stand-in is shown.</p>`;
    } else if (active.phase === 'ok' && active.result) {
      const r = active.result;
      const size = `${Number(r.width)} &times; ${Number(r.height)} px`;
      result = `<figure class="pv-figure"><img src="data:${escapeHTML(r.mime || 'image/png')};base64,${escapeHTML(r.image_b64 || '')}" width="${Number(r.width)}" height="${Number(r.height)}" alt="Simulated ${escapeHTML(target.label)} example, ${escapeHTML(previewStateLabel(r.state))} state"></figure>
        <p class="pv-caption"><strong>Preview state</strong> &middot; ${escapeHTML(target.label)} &middot; ${escapeHTML(previewStateLabel(r.state))} &middot; fixture ${escapeHTML(r.fixture)} &middot; ${size}. A simulated example drawn from the current draft&rsquo;s settings, not real data. Live and the panel are unchanged.</p>`;
    }
    body = `<div class="pv-buttons seg" role="group" aria-label="Preview state for ${escapeHTML(target.label)}">${buttons}${exit}</div>${result}`;
  }
  return `<div class="preview-state" data-preview-phase="${escapeHTML(active.phase)}">${head}${body}</div>`;
}

function patchPreviewState() {
  const el = document.getElementById('previewState');
  if (!el) return;
  const html = previewStateHTML();
  if (el.__pv === html) return;
  const focused = document.activeElement;
  const inside = focused && el.contains(focused);
  const focusState = inside ? focused.dataset.previewState : null;
  const focusExit = inside && focused.hasAttribute('data-preview-exit');
  el.innerHTML = html;
  el.__pv = html;
  if (focusState) el.querySelector(`[data-preview-state="${CSS.escape(focusState)}"]`)?.focus();
  else if (focusExit) (el.querySelector('[data-preview-exit]') || el.querySelector('[data-preview-state]'))?.focus();
}

document.addEventListener('click', (event) => {
  const el = event.target && event.target.closest ? event.target.closest('[data-preview-state], [data-preview-exit]') : null;
  if (!el) return;
  if (el.hasAttribute('data-preview-exit')) {
    previewReset();
    patchPreviewState();
    document.querySelector('#previewState [data-preview-state]')?.focus();
  } else {
    requestPreviewState(el.dataset.previewState);
  }
});
