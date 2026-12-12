// providers.js: the Add provider stepper in the Sources space.
// Shared scope with the other editor files; see README.md. Built from the
// provider manifest alone (GET /providers): no per-provider code here.
// Steps: 1 what it is, 2 settings, 3 test, 4 enable. Test never stores settings.

let providerList = null;
let providerListFailed = false;
let providerListRequest = 0;
let providerListAt = 0;
// null, or { provider, step, values, result, notice, pending, done }
let providerStepper = null;
let providerManagement = null;
let providerManagementNotice = '';
const PROVIDER_MANIFEST_LIMIT = 32 * 1024;
const PROVIDER_STATE_LABELS = { installed: 'Installed', enabled: 'Enabled', invalid: 'Invalid' };
const PROVIDER_ERROR_HINTS = {
  unreachable: 'Studio could not reach the host. Check your network and the address.',
  timeout: 'The host took too long to answer. Try again later.',
  bad_response: 'The host answered with something that is not JSON this provider understands.',
  too_large: 'The response was larger than the 1 MB limit.',
  mapping_failed: 'The response had none of the fields this provider reads. Check the settings.',
  rate_limited: 'The host asked Studio to slow down. Wait a few minutes and test again.',
  busy: 'Another test is running. Try again in a moment.',
};

function providerErrorHint(code) {
  if (PROVIDER_ERROR_HINTS[code]) return PROVIDER_ERROR_HINTS[code];
  if (/^http_404$/.test(code)) return 'The host says that address does not exist. Check the settings for a typo.';
  if (/^http_(401|403)$/.test(code)) return 'The host refused the request. This provider cannot use a key, so it may need one it cannot have.';
  return 'The host returned an error.';
}

function loadProviders(force) {
  // The time guard holds after a failure too. Without it a failed
  // /providers is retried by every render, and the finally below renders
  // again: the Sources space then re-renders in a tight loop.
  if (!force && providerListAt && Date.now() - providerListAt < SOURCES_REFRESH_MS) return;
  const request = ++providerListRequest;
  providerListAt = Date.now();
  return fetch('/providers').then(response => {
    if (!response.ok) throw new Error('providers unavailable');
    return response.json();
  }).then(payload => {
    if (request !== providerListRequest) return;
    providerList = Array.isArray(payload.providers) ? payload.providers : [];
    providerListFailed = false;
  }).catch(() => {
    if (request === providerListRequest) providerListFailed = true;
  }).finally(() => {
    if (request === providerListRequest && activeSpace === 'sources' && !providerStepper) renderSourcesKeepingFocus();
  });
}

function providerRequest(path, body, approval) {
  const headers = { 'Content-Type': 'application/json' };
  if (approval) headers['X-Provider-Approval'] = approval;
  return fetch(path, {
    method: 'POST', headers, body,
  }).then(async response => {
    let payload = {};
    try { payload = await response.json(); } catch (e) { payload = {}; }
    if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Request failed.');
    return payload;
  });
}

function providerPost(id, action, settings, approval) {
  return providerRequest(`/providers/${encodeURIComponent(id)}/${action}`, JSON.stringify({ settings }), approval);
}

function providerById(id) {
  return (providerList || []).find(p => p.id === id) || null;
}

// A typed value for one setting, or { error } with the reason.
function providerFieldValue(field, raw) {
  if (field.type === 'boolean') return { value: !!raw };
  if (field.type === 'choice') return field.choices.includes(raw) ? { value: raw } : { error: 'Choose one of the options.' };
  const text = raw === undefined || raw === null ? '' : String(raw).trim();
  if (text === '') return field.required ? { error: 'Required.' } : { value: field.default };
  if (field.type === 'number') {
    const n = Number(text);
    if (!Number.isFinite(n)) return { error: 'Enter a number.' };
    if (field.minimum !== null && n < field.minimum) return { error: `At least ${field.minimum}.` };
    if (field.maximum !== null && n > field.maximum) return { error: `At most ${field.maximum}.` };
    return { value: n };
  }
  if (text.length > field.max_length) return { error: `At most ${field.max_length} characters.` };
  if (field.pattern) {
    let ok = true;
    try { ok = new RegExp(`^(?:${field.pattern})$`).test(text); } catch (e) { ok = true; }
    if (!ok) return { error: 'This does not look right for this provider.' };
  }
  return { value: text };
}

// { values } when every field is valid, else { errors: {key: reason} }.
function providerCheckValues(provider, draft) {
  const values = {}; const errors = {};
  provider.settings.forEach(field => {
    const result = providerFieldValue(field, draft[field.key]);
    if (result.error) errors[field.key] = result.error; else values[field.key] = result.value;
  });
  return Object.keys(errors).length ? { errors } : { values };
}

// Boolean and choice controls show a value from the start, so the draft must
// hold it too; a required text or number setting starts empty.
function providerDraftDefaults(provider) {
  const draft = {};
  provider.settings.forEach(field => {
    if (field.type === 'boolean' || field.type === 'choice') draft[field.key] = field.default;
    else if (!field.required && field.default !== null && field.default !== '') draft[field.key] = String(field.default);
  });
  return draft;
}

// Place a My data widget bound to the provider. The three targets carry the
// same labels as the Add widget browser, so each says what it will replace.
function providerPlace(provider, target) {
  sendOp({ type: 'dropWidget', widget: 'push_data', target });
  const region = target === 'right' ? 1 : 0;
  sendOp({ type: 'setWidgetSetting', region, key: 'dataset', value: provider.id });
  sendOp({ type: 'setWidgetSetting', region, key: 'title', value: provider.title });
}

function providerPlacementHTML() {
  return ['center', 'left', 'right'].map(target =>
    `<button type="button" data-provider-place="${target}">${escapeHTML(placementLabel(target))}</button>`).join(' ');
}

function providerCardHTML(p) {
  const remove = p.removable ? ` <button type="button" data-provider-remove="${escapeHTML(p.id)}">Remove</button>` : '';
  if (p.state === 'invalid') {
    return `<li class="source-card" data-provider-card="${escapeHTML(p.id)}" data-provider-state="invalid"><div class="source-card-head"><h3>${escapeHTML(p.id)}</h3><span class="source-state-label">Invalid</span></div><p class="source-reason">${escapeHTML(p.reason || '')}</p>${remove}</li>`;
  }
  const action = p.state === 'enabled'
    ? `<button type="button" data-provider-open="${escapeHTML(p.id)}">Change settings</button> <button type="button" data-provider-disable="${escapeHTML(p.id)}">Disable</button>`
    : `<button type="button" data-provider-open="${escapeHTML(p.id)}">Set up</button>`;
  return `<li class="source-card" data-provider-card="${escapeHTML(p.id)}" data-provider-state="${escapeHTML(p.state)}">
    <div class="source-card-head"><h3>${escapeHTML(p.title)}</h3><span class="source-state-label">${escapeHTML(PROVIDER_STATE_LABELS[p.state] || p.state)}</span></div>
    <p class="behavior-note">Contacts ${escapeHTML(p.host)}, about every ${escapeHTML(providerIntervalText(p.interval_seconds))}. Source: ${escapeHTML(p.source_id)}</p>
    <div class="source-form-row">${action}${remove}</div></li>`;
}

function providerIntervalText(seconds) {
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
}

function providerFieldHTML(field, draft, errors) {
  const id = `providerField-${field.key}`;
  const value = draft[field.key] === undefined ? '' : draft[field.key];
  const err = errors && errors[field.key] ? `<p class="source-setup-notice" role="status" data-provider-error="${escapeHTML(field.key)}">${escapeHTML(errors[field.key])}</p>` : '';
  let control;
  if (field.type === 'boolean') control = `<label class="source-check"><input id="${id}" type="checkbox" data-provider-field="${escapeHTML(field.key)}" ${value ? 'checked' : ''}> ${escapeHTML(field.label)}</label>`;
  else if (field.type === 'choice') control = `<label for="${id}">${escapeHTML(field.label)}</label><select id="${id}" data-provider-field="${escapeHTML(field.key)}">${field.choices.map(c => `<option ${c === value ? 'selected' : ''}>${escapeHTML(c)}</option>`).join('')}</select>`;
  else control = `<label for="${id}">${escapeHTML(field.label)}${field.required ? '' : ' (optional)'}</label><input id="${id}" data-provider-field="${escapeHTML(field.key)}" ${field.type === 'number' ? 'inputmode="decimal"' : `maxlength="${field.max_length}"`} autocomplete="off" value="${escapeHTML(String(value))}">`;
  return control + err;
}

function providerStepperHTML() {
  const st = providerStepper;
  const p = st.provider;
  const names = ['What it is', 'Settings', 'Test', 'Enable'];
  const head = `<ol class="provider-steps" aria-label="Steps">${names.map((n, i) => `<li ${i + 1 === st.step ? 'aria-current="step"' : ''}>${i + 1}. ${n}</li>`).join('')}</ol>`;
  const notice = st.notice ? `<p class="source-setup-notice" role="status" data-provider-notice>${escapeHTML(st.notice)}</p>` : '';
  let body = '';
  if (st.step === 1) {
    body = `<p>${escapeHTML(p.title)} reads public data from <strong>${escapeHTML(p.host)}</strong> about every ${escapeHTML(providerIntervalText(p.interval_seconds))}. It sends no key and stores no secret. Enabling it approves contact with that host.</p>
      <div class="source-form-row"><button type="button" data-provider-next>Continue</button> <button type="button" data-provider-cancel>Cancel</button></div>`;
  } else if (st.step === 2) {
    body = `${p.settings.length ? p.settings.map(f => providerFieldHTML(f, st.values, st.errors)).join('') : '<p>This provider has no settings.</p>'}
      <div class="source-form-row"><button type="button" data-provider-back>Back</button> <button type="button" data-provider-next>Continue</button> <button type="button" data-provider-cancel>Cancel</button></div>`;
  } else if (st.step === 3) {
    let result = '<p class="behavior-note">Test fetches once with these settings. Nothing is saved.</p>';
    if (st.pending) result = '<p class="behavior-note" role="status">Testing&hellip;</p>';
    else if (st.result && st.result.ok) result = `<p role="status" data-provider-result="ok">Works. ${escapeHTML(st.result.title)}</p><ul>${Object.entries(st.result.fields).map(([k, v]) => `<li>${escapeHTML(k)}: ${escapeHTML(v === null ? 'no value' : String(v))}</li>`).join('')}</ul>`;
    else if (st.result) result = `<p class="source-setup-notice" role="status" data-provider-result="${escapeHTML(st.result.code)}">Test failed (${escapeHTML(st.result.code)}). ${escapeHTML(providerErrorHint(st.result.code))}</p>`;
    body = `${result}<div class="source-form-row"><button type="button" data-provider-back>Back</button> <button type="button" data-provider-test ${st.pending ? 'disabled' : ''}>Run test</button> <button type="button" data-provider-next ${st.result && st.result.ok ? '' : 'disabled'}>Continue</button> <button type="button" data-provider-cancel>Cancel</button></div>`;
  } else if (st.done) {
    body = `<p role="status" data-provider-result="enabled">Enabled. Studio is polling ${escapeHTML(p.host)}.</p>
      ${st.placed ? `<p role="status" data-provider-placed>Added a My data widget bound to ${escapeHTML(p.id)}. Find it in the editor.</p>`
        : `<p>Show it on the display as a My data widget:</p><div class="source-form-row" role="group" aria-label="Place the widget">${providerPlacementHTML()}</div>`}
      <div class="source-form-row"><button type="button" data-provider-cancel>${st.placed ? 'Done' : 'Skip'}</button></div>`;
  } else {
    body = `<p>Enable ${escapeHTML(p.title)} and start polling ${escapeHTML(p.host)}?</p>
      <div class="source-form-row"><button type="button" data-provider-back>Back</button> <button type="button" data-provider-enable ${st.pending ? 'disabled' : ''}>Enable</button> <button type="button" data-provider-cancel>Cancel</button></div>`;
  }
  return `<section class="source-setup-card provider-stepper" aria-labelledby="provider-stepper-title" data-provider-stepper="${escapeHTML(p.id)}"><h2 id="provider-stepper-title">Set up ${escapeHTML(p.title)}</h2>${head}${notice}${body}</section>`;
}

function providersSectionHTML() {
  if (providerListFailed && !providerList) return '<section class="source-setup"><h2>Providers</h2><p class="behavior-note" role="status">Providers could not be loaded.</p></section>';
  if (!providerList) return '';
  const cards = providerList.length ? `<ul class="source-list">${providerList.map(providerCardHTML).join('')}</ul>` : '<p class="behavior-note">No providers installed.</p>';
  const notice = providerManagementNotice
    ? `<p class="source-setup-notice" role="status" data-provider-management-notice>${escapeHTML(providerManagementNotice)}</p>`
    : '';
  return `<section class="source-setup" aria-labelledby="providers-title" data-providers><h2 id="providers-title">Providers</h2>
    <p class="behavior-note">Providers read public JSON over HTTPS with no key. Each shows the host it contacts before you enable it.</p>
    ${providerStepper ? providerStepperHTML() : providerManagement ? providerManagementHTML() + notice : `
      <div class="source-form-row"><button id="provider-add" type="button" data-provider-add>Add provider</button></div>${notice}${cards}`}</section>`;
}

function providerManagementHTML() {
  const action = providerManagement;
  const disabled = action.pending ? 'disabled' : '';
  const adding = action.kind === 'add';
  const details = adding
    ? `<p>Choose a provider manifest JSON file. Set it up separately to start polling.</p>
       <button id="provider-choose" type="button" data-provider-choose ${disabled}>Choose file</button>
       ${action.file ? `<p>${escapeHTML(action.file.name)}</p>` : ''}`
    : `<p>Remove ${escapeHTML(action.title)}? Studio will delete its manifest and settings. Widgets using this provider will lose its data.</p>`;
  return `<section class="source-setup-card" aria-labelledby="provider-action-title">
    <h3 id="provider-action-title">${adding ? 'Add provider' : 'Remove provider'}</h3>
    ${details}
    <div class="source-form-row">
      <button id="provider-confirm" type="button" data-provider-confirm ${disabled}>${adding ? 'Import' : 'Remove'}</button>
      <button id="provider-manage-cancel" type="button" data-provider-manage-cancel ${disabled}>Cancel</button>
    </div></section>`;
}

function openProviderManagement(action, focus) {
  providerManagement = action;
  providerManagementNotice = '';
  providerRerender();
  document.getElementById(focus)?.focus();
}

async function confirmProviderManagement(action) {
  if (action.pending || editsPaused() || (action.kind === 'add' && !action.file)) return;
  action.pending = true;
  providerManagementNotice = action.kind === 'add' ? 'Importing…' : 'Removing…';
  providerRerender();
  try {
    if (action.kind === 'add') {
      await providerRequest('/providers', action.file);
      providerManagementNotice = 'Provider installed. Choose Set up to test and enable it.';
    } else {
      await providerPost(action.id, 'remove', {});
      providerManagementNotice = 'Provider removed.';
      loadSources();
    }
    await loadProviders(true);
    providerManagement = null;
  } catch (error) {
    providerManagementNotice = error.message;
  } finally {
    action.pending = false;
    if (activeSpace === 'sources') {
      providerRerender();
      document.getElementById(providerManagement ? 'provider-confirm' : 'provider-add')?.focus();
    }
  }
}

function wireProviderManagement(paused) {
  const add = document.querySelector('[data-provider-add]');
  if (add) {
    add.disabled = paused;
    add.onclick = () => openProviderManagement({ kind: 'add', file: null, pending: false }, 'provider-choose');
  }
  document.querySelectorAll('[data-provider-remove]').forEach(button => {
    button.disabled = paused;
    button.onclick = () => {
      const p = providerById(button.dataset.providerRemove);
      if (p?.removable) openProviderManagement({ kind: 'remove', id: p.id, title: p.title || p.id, pending: false }, 'provider-manage-cancel');
    };
  });
  const action = providerManagement;
  if (!action) return;
  const choose = document.querySelector('[data-provider-choose]');
  if (choose) choose.onclick = () => {
    // Keep the native picker independent of the Sources refresh render.
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.json,application/json';
    input.onchange = () => {
      if (providerManagement !== action || !input.files.length) return;
      const file = input.files[0];
      action.file = file.size <= PROVIDER_MANIFEST_LIMIT ? file : null;
      providerManagementNotice = action.file ? '' : 'Manifest is over 32 KiB.';
      if (activeSpace === 'sources') {
        providerRerender();
        document.getElementById(action.file ? 'provider-confirm' : 'provider-choose')?.focus();
      }
    };
    input.click();
  };
  const confirm = document.querySelector('[data-provider-confirm]');
  confirm.disabled = paused || action.pending || (action.kind === 'add' && !action.file);
  confirm.onclick = () => confirmProviderManagement(action);
  document.querySelector('[data-provider-manage-cancel]').onclick = () => {
    providerManagement = null;
    providerManagementNotice = '';
    providerRerender();
    const remove = Array.from(document.querySelectorAll('[data-provider-remove]'))
      .find(button => button.dataset.providerRemove === action.id);
    (remove || document.getElementById('provider-add'))?.focus();
  };
}

function providerRerender() { renderSourcesKeepingFocus(); }

function wireProviders() {
  const paused = editsPaused();
  wireProviderManagement(paused);
  document.querySelectorAll('[data-provider-open]').forEach(button => {
    button.onclick = () => {
      const p = providerById(button.dataset.providerOpen);
      if (!p) return;
      providerManagementNotice = '';
      providerStepper = { provider: p, step: 1, values: providerDraftDefaults(p), errors: null, result: null, notice: '', pending: false, done: false };
      providerRerender();
    };
  });
  document.querySelectorAll('[data-provider-disable]').forEach(button => {
    button.disabled = paused;
    button.onclick = () => {
      if (editsPaused()) return;
      providerPost(button.dataset.providerDisable, 'disable', {}).catch(() => {}).finally(() => loadProviders(true));
    };
  });
  const st = providerStepper;
  if (!st) return;
  const p = st.provider;
  document.querySelectorAll('[data-provider-field]').forEach(input => {
    input.oninput = input.onchange = () => {
      st.values[input.dataset.providerField] = input.type === 'checkbox' ? input.checked : input.value;
      st.result = null;
    };
  });
  document.querySelectorAll('[data-provider-place]').forEach(button => {
    button.disabled = paused;
    button.onclick = () => {
      if (editsPaused()) return;
      providerPlace(p, button.dataset.providerPlace);
      st.placed = true;
      providerRerender();
    };
  });
  const cancel = document.querySelector('[data-provider-cancel]');
  if (cancel) cancel.onclick = () => { providerStepper = null; loadProviders(true); providerRerender(); };
  const back = document.querySelector('[data-provider-back]');
  if (back) back.onclick = () => { st.step -= 1; st.notice = ''; providerRerender(); };
  const next = document.querySelector('[data-provider-next]');
  if (next) next.onclick = () => {
    if (st.step === 2) {
      const checked = providerCheckValues(p, st.values);
      if (checked.errors) { st.errors = checked.errors; st.notice = 'Fix the highlighted settings to continue.'; providerRerender(); return; }
      st.errors = null; st.values = Object.assign({}, st.values);
    }
    st.step += 1; st.notice = ''; providerRerender();
  };
  const test = document.querySelector('[data-provider-test]');
  if (test) test.onclick = () => {
    const checked = providerCheckValues(p, st.values);
    if (checked.errors) { st.step = 2; st.errors = checked.errors; providerRerender(); return; }
    st.pending = true; st.result = null; st.notice = '';
    providerRerender();
    providerPost(p.id, 'test', checked.values, p.approval).then(payload => { st.result = payload; })
      .catch(error => { st.result = null; st.notice = error.message; })
      .finally(() => { st.pending = false; providerRerender(); });
  };
  const enable = document.querySelector('[data-provider-enable]');
  if (enable) {
    enable.disabled = paused || st.pending;
    enable.onclick = () => {
      if (editsPaused()) return;
      const checked = providerCheckValues(p, st.values);
      if (checked.errors) { st.step = 2; st.errors = checked.errors; providerRerender(); return; }
      st.pending = true; st.notice = '';
      providerRerender();
      providerPost(p.id, 'enable', checked.values, p.approval).then(() => { st.done = true; sourcesAt = 0; loadSources(); })
        .catch(error => { st.notice = error.message; })
        .finally(() => { st.pending = false; loadProviders(true); providerRerender(); });
    };
  }
}
