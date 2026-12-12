// automation.js: Automation (Behavior) space, rules, and the Why is this showing? drawer.
// Shared scope with the other editor files; see README.md.

// --- Automation rules (read-only) -----------------------------------------
// The display controller's rule list, fetched when the Advanced pocket opens
// (U22: debug layer never loads at page load). Read-only by decision: the
// Console lists what automation enforces; it never edits rules, and the
// server never writes them.
let automationRules = null;
let rulesFailed = false;

function fetchRulesOnce() {
  if (automationRules !== null || rulesFailed) return;
  fetch('/rules').then(response => {
    if (!response.ok) throw new Error(`status ${response.status}`);
    return response.json();
  }).then(payload => {
    automationRules = payload;
    render();
  }).catch(() => {
    rulesFailed = true;
    render();
  });
}

// Agent alert switches (2026-09-22): turn the full-panel "Agent needs
// input" interrupt and the "finished work" toast on or off. The server
// applies them live and saves them to settings.json.
function agentAlertsHTML() {
  const alerts = displayInfo && displayInfo.alerts;
  if (!alerts) return '';
  const row = (key, label) =>
    `<label class="alert-toggle"><input type="checkbox" data-alert-setting="${key}"` +
    `${alerts[key] ? ' checked' : ''}><span>${label}</span></label>`;
  return `<h2>Agent alerts</h2><div class="alert-box">` +
    row('interrupt_enabled', 'Full-panel interrupt when an agent needs input') +
    row('toast_enabled', 'Toast when an agent finishes work') +
    `</div><h2>Service status</h2><div class="alert-box">` +
    row('status_alert_enabled', 'Headline when a tracked service has a problem') +
    row('status_toast_enabled', 'Toast on a major outage') +
    `</div><h2>Scores</h2><div class="alert-box">` +
    row('scores_goal_toast_enabled', 'Goal toasts (Austin FC)') +
    row('scores_final_toast_enabled', 'Final toasts') +
    `</div>`;
}

function automationRulesHTML() {
  if (rulesFailed) {
    return `<h2>Automation rules</h2><div class="automation-box"><div class="automation-copy">Rules unavailable</div></div>`;
  }
  if (!automationRules) return '';
  const rows = automationRules.rules.map(rule => {
    const cond = rule.if || {};
    const text = cond.time
      ? `the time is ${escapeHTML(ruleTimeText(cond.time))}`
      : `${escapeHTML(cond.source)} is ${escapeHTML(cond.state)}`;
    return `<div class="automation-rule">if ${text} &rarr; slot ${rule.show}</div>`;
  }).join('');
  const warnings = automationRules.warnings.map(w =>
    `<div class="automation-warning"><span class="warning-mark">!</span>${escapeHTML(w)}</div>`
  ).join('');
  const body = rows + warnings ||
    '<div class="automation-copy">No rules configured</div>';
  return `<h2>Automation rules</h2><div class="automation-box">${body}</div>`;
}

// --- Why is this showing? --------------------------------------------------
// The live decision trace plus per-region source state, fetched from /why.
// U22: this is debug layer, so it renders only inside the Advanced pocket
// and is fetched only while that pocket is open - never at page load. A
// display transition while the pocket is closed just marks it stale;
// opening the pocket is what triggers the (re)fetch.
let whyData = null;
let whyFailed = false;
let whyStale = true;

function whySectionHTML() {
  if (whyFailed) {
    // The Refresh button stays available in the failed branch: it is the
    // recovery affordance, and refreshWhy() clears the latch on retry.
    return `<h2>Why is this showing? <button id="refreshWhy">Refresh</button></h2><div class="why-box"><div class="automation-copy">Why unavailable</div></div>`;
  }
  if (!whyData) return '';
  const d = whyData.decision;
  const ruleRows = (d.evaluated || []).map(e =>
    `<div class="automation-rule">rule ${e.rule}: ${e.matched ? 'matched' : 'no match'}</div>`
  ).join('');
  const ruleBody = ruleRows || '<div class="automation-copy">no rules evaluated at this tier</div>';
  const regionRows = whyData.regions.map(r => {
    if (!r.widget) return `<div class="automation-rule">region ${r.index}: empty</div>`;
    const source = r.source ? ` (source ${escapeHTML(r.source)})` : '';
    const state = r.state ? escapeHTML(r.state) : 'no source';
    const pill = r.pill ? ` (${escapeHTML(r.pill)})` : '';
    const fallback = r.fallback_active ? ` &mdash; fallback ${escapeHTML(r.fallback)} showing` : '';
    return `<div class="automation-rule">region ${r.index}: ${escapeHTML(r.widget)}${source} &mdash; ${state}${pill}${fallback}</div>`;
  }).join('');
  const interrupt = displayInfo.interrupt && displayInfo.interrupt.active
    ? `<div class="automation-rule">interrupt: ${escapeHTML(displayInfo.interrupt.source)} is waiting for input</div>`
    : '';
  const body =
    `<div class="automation-rule"><strong>${escapeHTML(d.tier)} &mdash; ${escapeHTML(d.reason)}</strong></div>`
    + ruleBody + regionRows + interrupt;
  return `<h2>Why is this showing? <button id="refreshWhy">Refresh</button></h2><div class="why-box">${body}</div>`;
}

function refreshWhy() {
  whyFailed = false;
  if (!advancedOpen && !whyDrawerOpen && activeSpace !== 'behavior' && activeSpace !== 'sources') {
    whyStale = true;
    return;
  }
  whyStale = false;
  fetch('/why').then(response => {
    if (!response.ok) throw new Error(`status ${response.status}`);
    return response.json();
  }).then(payload => {
    whyData = payload;
    rerenderKeepingFocus();
  }).catch(() => {
    whyFailed = true;
    rerenderKeepingFocus();
  });
}

// A refresh while the Why drawer or Behavior is open rebuilds the shell;
// keep keyboard focus on the same control.
function rerenderKeepingFocus() {
  if (activeSpace === 'sources') { renderSourcesKeepingFocus(); return; }
  const focused = document.activeElement && document.activeElement.id;
  render();
  if (focused) document.getElementById(focused)?.focus();
}

// --- S07: Behavior space and Why drawer -----------------------------------
// Everything here reads /why, /rules and the ws display dict; nothing is
// inferred from the selected editor scene. A field the evidence does not
// carry says so.
const PRECEDENCE = [
  { tier: 'agent-waiting', name: 'Agent waiting', rule: 'An agent that needs input takes the whole panel.' },
  { tier: 'manual-override', name: 'Manual override', rule: 'A scene you chose to show stays until you resume automation.' },
  { tier: 'rule-match', name: 'First matching rule', rule: 'The first rule, in list order, whose condition holds.' },
  { tier: 'active-slot', name: 'Saved fallback scene', rule: 'Shows when nothing above claims the display.' },
];

function whyDecision() {
  return whyData && whyData.decision && !whyFailed ? whyData.decision : null;
}

function tierName(tier) {
  const found = PRECEDENCE.find(item => item.tier === tier);
  return found ? found.name : 'Unknown';
}

// Status of one tier against the decision /why reports: the winner, a tier
// above it (it did not claim), the tier underneath an interrupt, or one
// the winner made moot. Without /why every tier is unknown.
function tierStatus(tier) {
  const d = whyDecision();
  if (!d) return { key: 'unknown', text: 'Unknown' };
  const rank = item => PRECEDENCE.findIndex(entry => entry.tier === item);
  if (tier === d.tier) return { key: 'winning', text: 'Winning now' };
  if (d.underlying && tier === d.underlying.tier) return { key: 'under', text: 'Underneath' };
  if (rank(tier) < rank(d.tier)) return { key: 'inactive', text: 'Not active' };
  return { key: 'moot', text: 'Not needed' };
}

// A schedule condition (2026-12-07): `days` is optional in the file and the
// server fills the full week, so the UI can show a plain label.
function ruleTimeText(time) {
  const days = Array.isArray(time.days) ? time.days : ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
  const label = days.length === 7
    ? 'every day'
    : days.map(day => day.charAt(0).toUpperCase() + day.slice(1)).join(', ');
  return `${time.start}-${time.end} on ${label}`;
}

function ruleText(rule) {
  const cond = rule.if || {};
  if (cond.time) {
    return `When the time is ${escapeHTML(ruleTimeText(cond.time))} &rarr; Show ${sceneName(rule.show)}`;
  }
  return `When ${escapeHTML(cond.source)} is ${escapeHTML(cond.state)} &rarr; Show ${sceneName(rule.show)}`;
}

function ruleStatus(index) {
  const d = whyDecision();
  if (!d) return { key: 'unknown', text: 'Unknown' };
  if (d.tier === 'agent-waiting') {
    const under = d.underlying;
    if (under && under.tier === 'rule-match' && under.rule === index) return { key: 'winning', text: 'Matching underneath' };
    return { key: 'moot', text: 'Unknown while an agent waits' };
  }
  const entry = (d.evaluated || []).find(e => e.rule === index);
  if (!entry) return { key: 'moot', text: 'Not evaluated' };
  return entry.matched ? { key: 'winning', text: 'Matching' } : { key: 'inactive', text: 'Not matching' };
}

function ladderDetailHTML(tier) {
  if (tier === 'manual-override') {
    return displayInfo.override ? `${sceneName(displayInfo.slot)} is held on the display.` : 'No scene is being held.';
  }
  if (tier === 'rule-match') {
    const count = automationRules ? automationRules.rules.length : null;
    return count === null ? 'Rules are loading.' : `${count} ${count === 1 ? 'rule' : 'rules'}, checked in order.`;
  }
  if (tier === 'active-slot') {
    return `${sceneName(sceneSlots.active)} is the saved fallback.`;
  }
  const interrupt = displayInfo.interrupt;
  if (interrupt && interrupt.active) return `${escapeHTML(interrupt.source)} is waiting for input.`;
  return displayInfo.alerts && displayInfo.alerts.interrupt_enabled === false
    ? 'Turned off in notifications below.' : 'No agent is waiting.';
}

function ladderHTML() {
  const items = PRECEDENCE.map((item, i) => {
    const status = tierStatus(item.tier);
    return `<li class="ladder-step" data-tier="${item.tier}" data-status="${status.key}">
      <span class="ladder-num">${i + 1}</span>
      <div class="ladder-body"><strong>${item.name}</strong><span>${item.rule}</span><em>${ladderDetailHTML(item.tier)}</em></div>
      <span class="ladder-status">${status.text}</span>
    </li>`;
  }).join('');
  const note = whyDecision() ? '' : '<p class="behavior-note" role="status">The current decision is not available, so no tier is marked.</p>';
  return `<ol class="ladder" aria-label="Decision order, highest first">${items}</ol>${note}`;
}

function behaviorRulesHTML() {
  if (rulesFailed) return '<p class="behavior-note" role="status">Rules could not be loaded.</p>';
  if (!automationRules) return '<p class="behavior-note" role="status">Loading rules&hellip;</p>';
  const warnings = automationRules.warnings.map(w =>
    `<p class="behavior-warning"><span class="warning-mark">!</span>${escapeHTML(w)}</p>`).join('');
  if (!automationRules.rules.length) {
    return `<p class="behavior-note">No rules. The saved fallback shows whenever nothing else claims the display.</p>${warnings}`;
  }
  const rows = automationRules.rules.map((rule, i) => {
    const status = ruleStatus(i);
    return `<li class="rule-row${focusRule === i ? ' is-focus' : ''}" data-rule="${i}" data-status="${status.key}" tabindex="-1">
      <span class="rule-order">${i + 1}</span><span class="rule-text">${ruleText(rule)}</span><span class="rule-status">${status.text}</span>
    </li>`;
  }).join('');
  return `<ol class="rule-list" aria-label="Automation rules in list order">${rows}</ol>
    <p class="behavior-note">A rule applies while its condition matches. Rules are read-only here.</p>${warnings}`;
}

function overrideControlHTML() {
  const showButtons = [1, 2, 3, 4].filter(n => sceneSlots.saved[n - 1]).map(n =>
    `<button type="button" class="scene-slot-show" data-show-slot="${n}">Show ${sceneName(n)}</button>`).join('');
  const interruptNote = displayInfo.interrupt && displayInfo.interrupt.active
    ? '<p class="behavior-note" role="status">An agent is waiting, so it is on the display above this override. The override returns when it clears.</p>'
    : '<p class="behavior-note">An agent waiting for input temporarily outranks a held scene.</p>';
  if (displayInfo.override) {
    return `<div class="override-state" role="status"><strong>Manual override</strong> ${sceneName(displayInfo.slot)} is held on the display.
      <button id="resumeAutomation" type="button">Resume automation</button></div>${interruptNote}`;
  }
  return `<p class="behavior-note">No scene is held. Automation decides what shows.</p>
    <div class="override-buttons">${showButtons || '<span class="behavior-note">Save a scene to show it here.</span>'}</div>${interruptNote}`;
}

function fallbackControlHTML() {
  const options = [1, 2, 3, 4].map(n =>
    `<option value="${n}" ${n === sceneSlots.active ? 'selected' : ''} ${sceneSlots.saved[n - 1] ? '' : 'disabled'}>${sceneName(n)}${sceneSlots.saved[n - 1] ? '' : ' (empty)'}</option>`).join('');
  return `<label class="field" for="fallbackSlot"><span>Fallback scene</span></label>
    <select id="fallbackSlot">${options}</select>
    <p class="behavior-note">Shown when no agent is waiting, nothing is held and no rule matches.</p>`;
}

function behaviorNotificationsHTML() {
  const alerts = displayInfo && displayInfo.alerts;
  if (!alerts) return '<p class="behavior-note">Notification settings are not available.</p>';
  const row = (key, label) =>
    `<label class="alert-toggle"><input type="checkbox" data-alert-setting="${key}"${alerts[key] ? ' checked' : ''}><span>${label}</span></label>`;
  return row('interrupt_enabled', 'Full-panel interrupt when an agent needs input') +
    row('toast_enabled', 'Toast when an agent finishes work');
}

function behaviorViewHTML() {
  return `<main class="behavior-view" aria-label="Automation">
    <div class="behavior-inner" data-space-view="behavior">
      <h1>Automation</h1>
      <p class="behavior-lede">What decides what the panel shows. The highest tier that applies wins.</p>
      <section aria-labelledby="bh-order"><h2 id="bh-order">Decision order</h2>${ladderHTML()}</section>
      <section aria-labelledby="bh-override"><h2 id="bh-override">Manual override</h2>${overrideControlHTML()}</section>
      <section aria-labelledby="bh-rules"><h2 id="bh-rules">Rules</h2>${behaviorRulesHTML()}</section>
      <section aria-labelledby="bh-fallback"><h2 id="bh-fallback">Fallback</h2>${fallbackControlHTML()}</section>
      <section aria-labelledby="bh-notify"><h2 id="bh-notify">Notifications</h2>${behaviorNotificationsHTML()}</section>
    </div>
  </main>`;
}

function setSpace(space) {
  if (space === activeSpace) return;
  activeSpace = space;
  if (space !== 'sources') focusSourceId = null;
  if (browserOpen) { browserOpen = false; browserTarget = null; placingWidget = null; browserQuery = ''; }
  if (space === 'behavior') {
    fetchRulesOnce();
    if (whyData === null || whyStale) refreshWhy();
  }
  if (space === 'sources') {
    sourcesAt = 0;
    if (whyData === null || whyStale) refreshWhy();
  }
  render();
}

function whyRegionRowsHTML() {
  return whyData.regions.map(r => {
    if (!r.widget) return `<li>Region ${r.index + 1}: empty</li>`;
    const source = r.source ? `source ${escapeHTML(r.source)} <button type="button" class="source-link" data-goto-source="${escapeHTML(r.source)}">View source</button>` : 'no source';
    const state = r.state ? escapeHTML(r.state) : 'state unknown';
    const pill = r.pill ? ` (${escapeHTML(r.pill)})` : '';
    const fallback = r.fallback_active ? `; fallback ${escapeHTML(r.fallback)} is showing` : '';
    const error = r.render_error ? '; the widget failed to draw' : '';
    return `<li>Region ${r.index + 1}: ${escapeHTML(labelFor(r.widget))}, ${source}, ${state}${pill}${fallback}${error}</li>`;
  }).join('');
}

function whyDrawerHTML() {
  if (!whyDrawerOpen) return '';
  const head = `<div class="pocket-head"><strong>Why this is showing</strong>
    <span><button id="whyRefresh" type="button">Refresh</button> <button id="whyClose" type="button">Close</button></span></div>`;
  let body;
  if (whyFailed) {
    body = '<p class="behavior-note" role="status">The runtime did not answer, so the cause of the current display is unknown. Try Refresh.</p>';
  } else if (!whyDecision()) {
    body = '<p class="behavior-note" role="status">Loading&hellip;</p>';
  } else {
    const d = whyDecision();
    const output = outputTruth();
    const ruleIndex = d.tier === 'rule-match' ? d.rule
      : (d.underlying && d.underlying.tier === 'rule-match' ? d.underlying.rule : null);
    const matched = ruleIndex === null ? ''
      : (automationRules && automationRules.rules[ruleIndex]
        ? `<div class="why-line"><dt>Matched rule${d.tier === 'rule-match' ? '' : ' (underneath)'}</dt><dd>Rule ${ruleIndex + 1}: ${ruleText(automationRules.rules[ruleIndex])}
          <button type="button" data-goto-rule="${ruleIndex}">View rule</button></dd></div>`
        : `<div class="why-line"><dt>Matched rule</dt><dd>Rule ${ruleIndex + 1}</dd></div>`);
    const underlying = d.underlying
      ? `<div class="why-line"><dt>Underneath</dt><dd>${tierName(d.underlying.tier)}: ${escapeHTML(d.underlying.reason)}${d.slot ? ` (${sceneName(d.slot)})` : ''}</dd></div>`
      : '';
    const override = displayInfo.override
      ? `<div class="why-line"><dt>Override</dt><dd>${sceneName(displayInfo.slot)} is held. <button type="button" data-goto-behavior="override">Open override control</button></dd></div>`
      : '';
    const steps = PRECEDENCE.map(item => {
      const st = tierStatus(item.tier);
      return `<li data-status="${st.key}"><strong>${item.name}</strong> ${st.text}</li>`;
    }).join('');
    body = `<dl class="why-lines">
        <div class="why-line"><dt>On the display</dt><dd>${escapeHTML(output.scene || 'Unknown')} &middot; ${escapeHTML(output.cause)}</dd></div>
        <div class="why-line"><dt>Winning tier</dt><dd>${tierName(d.tier)}: ${escapeHTML(d.reason)}</dd></div>
        ${matched}${underlying}${override}
        <div class="why-line"><dt>Decision changed</dt><dd>Not recorded</dd></div>
      </dl>
      <h3>Higher and lower tiers</h3><ol class="why-steps">${steps}</ol>
      <h3>Regions on the display</h3><ul class="why-regions">${whyRegionRowsHTML()}</ul>
      <button type="button" data-goto-behavior="order">Open Automation</button>`;
  }
  return `<div class="why-drawer" role="dialog" aria-modal="false" aria-label="Why this is showing">${head}${body}</div>`;
}

function openWhy() {
  whyDrawerOpen = true;
  settingsOpen = false;
  whyData = null;
  fetchRulesOnce();
  refreshWhy();
  render();
  document.getElementById('whyClose')?.focus();
}

function closeWhy() {
  if (!whyDrawerOpen) return;
  whyDrawerOpen = false;
  render();
  document.getElementById('truthWhy')?.focus();
}

function gotoBehavior(anchor, rule = null) {
  whyDrawerOpen = false;
  focusRule = rule;
  if (activeSpace !== 'behavior') setSpace('behavior'); else render();
  const target = rule !== null ? document.querySelector(`[data-rule="${rule}"]`)
    : document.getElementById(anchor === 'override' ? 'bh-override' : 'bh-order');
  if (target) {
    if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
    target.scrollIntoView({ block: 'center' });
    target.focus();
  }
}

function wireBehavior() {
  document.querySelectorAll('[data-space-go]').forEach(button => {
    button.onclick = () => setSpace(button.dataset.spaceGo);
  });
  const fallback = document.getElementById('fallbackSlot');
  if (fallback) fallback.onchange = () => sendOp({ type: 'setFallbackSlot', slot: +fallback.value });
  document.getElementById('whyClose')?.addEventListener('click', closeWhy);
  document.getElementById('whyRefresh')?.addEventListener('click', () => refreshWhy());
  document.querySelectorAll('[data-goto-rule]').forEach(button => {
    button.onclick = () => gotoBehavior('rules', +button.dataset.gotoRule);
  });
  document.querySelectorAll('[data-goto-behavior]').forEach(button => {
    button.onclick = () => gotoBehavior(button.dataset.gotoBehavior);
  });
}
