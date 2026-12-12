// scene-rail.js: Advanced editor's scene rail, Edit/Live modes, truth bar and override strip.
// Shared scope with the other editor files; see README.md.

// --- S05a: scene rail truth, Edit/Live modes and the truth bar -------------
// Four saved slots named Scene A-D. The rail reports four separate facts and
// never infers one from another: the selected editor slot
// (`sceneSlots.selected`), the persisted fallback (`sceneSlots.active`), the
// slot the ladder reports on the display (`displayInfo.slot`), and whether
// the selected draft is dirty. During an agent interrupt the ladder's slot is
// the saved scene underneath the notice, so it is badged Underlying scene,
// never On display. The truth bar reads only what the runtime reports
// (`display`, `device`, `live`): a rendered browser frame is never promoted
// into panel delivery.

const SCENE_LETTERS = ['A', 'B', 'C', 'D'];

function sceneName(n) {
  return `Scene ${SCENE_LETTERS[n - 1] || escapeHTML(String(n))}`;
}

function selectedSlot() {
  return sceneSlots.selected || sceneSlots.active || 1;
}

function agentNoticeShowing() {
  return displayInfo.tier === 'agent-waiting' ||
    !!(displayInfo.interrupt && displayInfo.interrupt.active);
}

// A playing (or starting) video owns the frame stream: the ladder's slot is
// then the scene underneath, never what the panel is showing.
function videoOutputActive() {
  return video.state === 'playing' || video.state === 'starting';
}

// True when the ladder's slot is not the visible output. The agent notice
// outranks everything (it stops video, 5A); a video takeover outranks the
// scene it covers. Both cases are badged "Underlying scene", never "On
// display" (contract point 3).
function sceneIsUnderneath() {
  return agentNoticeShowing() || videoOutputActive();
}

function displayedSlot() {
  return displayInfo.slot || null;
}

function clockLabel(epochSeconds) {
  return new Date(epochSeconds * 1000)
    .toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' });
}

// Saved-composition thumbnails (S01B): fetched on first view or a revision
// change only, never on the tick. A slot the server calls unavailable is
// shown as an explicit state with Retry; nothing is drawn in its place.
function syncThumbnails() {
  const metas = Array.isArray(sceneSlots.thumbnails) ? sceneSlots.thumbnails : [];
  metas.forEach(meta => {
    const slot = meta.slot;
    const prev = sceneThumbs[slot];
    if (!meta.revision) {
      if (prev && prev.src) URL.revokeObjectURL(prev.src);
      sceneThumbs[slot] = { revision: null, state: 'empty', src: null, requested: false, captured: null };
      return;
    }
    if (prev && prev.revision === meta.revision) {
      if (meta.captured_at_epoch) prev.captured = meta.captured_at_epoch;
      return;
    }
    if (prev && prev.src) URL.revokeObjectURL(prev.src);
    sceneThumbs[slot] = {
      revision: meta.revision, state: meta.state, src: null,
      requested: false, captured: meta.captured_at_epoch || null,
    };
    // A cached draw is safe to ask for at once; a fresh draw waits for a
    // clean draft below, because a Save landing mid-render supersedes the
    // revision (the server answers 409) and a save storm would only churn.
    if (meta.state === 'available') requestThumbnail(slot);
  });
  if (!dirty) {
    metas.forEach(meta => {
      const entry = sceneThumbs[meta.slot];
      if (entry && entry.revision && entry.state === 'pending' && !entry.requested) {
        requestThumbnail(meta.slot);
      }
    });
  }
}

function requestThumbnail(slot) {
  const entry = sceneThumbs[slot];
  if (!entry || !entry.revision || entry.requested) return;
  entry.requested = true;
  if (!entry.src) entry.state = 'pending';
  fetch(`/scene-thumbnails/${slot}?revision=${encodeURIComponent(entry.revision)}`)
    .then(async response => {
      if (sceneThumbs[slot] !== entry) return;
      if (response.status === 200) {
        const blob = await response.blob();
        if (sceneThumbs[slot] !== entry) return;
        entry.src = URL.createObjectURL(blob);
        entry.state = 'available';
      } else if (response.status === 204) {
        entry.state = 'empty';
      } else if (response.status === 409) {
        // The saved revision moved while this draw was in flight (a Save
        // landed). The next sceneSlots message carries the new revision.
        entry.requested = false;
        entry.state = 'pending';
      } else {
        let detail = '';
        try {
          detail = (await response.json()).detail || '';
        } catch (err) {
          detail = '';
        }
        entry.state = 'unavailable';
        entry.error = detail || 'the preview could not be drawn';
      }
      patchSceneRail();
    })
    .catch(() => {
      if (sceneThumbs[slot] !== entry) return;
      entry.state = 'unavailable';
      entry.error = 'the preview could not be loaded';
      patchSceneRail();
    });
}

function retryThumbnail(slot) {
  const entry = sceneThumbs[slot];
  if (!entry) return;
  // A retry asks again for the same revision: if the runtime still reports it
  // unavailable the state stays explicit, never an invented image.
  entry.requested = false;
  entry.error = null;
  entry.state = 'pending';
  requestThumbnail(slot);
}

function sceneThumbHTML(n) {
  const entry = sceneThumbs[n];
  if (!sceneSlots.saved?.[n - 1] && !(entry && entry.revision)) {
    return '<span class="scene-thumb" data-thumb-state="empty"><span class="thumb-diagram dashed"></span></span>';
  }
  if (entry && entry.state === 'available' && entry.src) {
    const captured = entry.captured ? `, captured ${clockLabel(entry.captured)}` : '';
    return `<span class="scene-thumb" data-thumb-state="available"><img class="scene-thumb-img" src="${entry.src}" alt="Saved composition preview of ${sceneName(n)}" title="Saved composition preview of ${sceneName(n)}${captured}"></span>`;
  }
  if (entry && entry.state === 'unavailable') {
    return `<span class="scene-thumb" data-thumb-state="unavailable"><span class="scene-thumb-unavailable">Preview unavailable</span></span>`;
  }
  return '<span class="scene-thumb" data-thumb-state="pending"><span class="scene-thumb-pending">Preview&hellip;</span></span>';
}

function sceneBadgesHTML(n) {
  const badges = [];
  const selected = selectedSlot() === n;
  if (selected) badges.push('<span class="scene-badge selected">Selected</span>');
  if (selected && dirty) badges.push('<span class="scene-badge draft">Draft</span>');
  if (displayedSlot() === n) {
    badges.push(sceneIsUnderneath()
      ? '<span class="scene-badge underlying">Underlying scene</span>'
      : '<span class="scene-badge on-display">On display</span>');
  }
  if (sceneSlots.active === n) badges.push('<span class="scene-badge fallback">Fallback</span>');
  return badges.join('');
}

function sceneSlotState(n) {
  return sceneSlots.saved?.[n - 1] ? 'Saved' : 'Empty';
}

function sceneThumbAria(n) {
  const bits = [sceneName(n), sceneSlotState(n)];
  if (selectedSlot() === n) bits.push(dirty ? 'Selected, Draft' : 'Selected');
  if (displayedSlot() === n) bits.push(sceneIsUnderneath() ? 'Underlying scene' : 'On display');
  if (sceneSlots.active === n) bits.push('Fallback');
  return bits.join(', ');
}

// U22 layout control, now the S05a scene rail: four saved slots in the
// toolbar, each with its real saved-composition thumbnail, its neutral name
// (Scene A-D) and truthful badges. An empty slot keeps its dashed placeholder
// and shows no image at all; an unavailable preview says so and offers Retry.
// The class and data names stay the ones the scene-slot gates already click;
// the dirty prompt keeps its save-or-discard-or-stay flow and ids.
function sceneSlotsHTML() {
  const thumbs = [1, 2, 3, 4].map(n => {
    const selected = selectedSlot() === n;
    const pinned = displayInfo.override && displayedSlot() === n;
    const showLabel = dirty && selected
      ? `Show the saved ${sceneName(n)} on the display; the unsaved draft is not shown`
      : `Show ${sceneName(n)} on the display, suspending automation`;
    const retry = sceneThumbs[n] && sceneThumbs[n].state === 'unavailable'
      ? `<button type="button" class="scene-thumb-retry" data-retry-thumb="${n}">Retry preview</button>`
      : '';
    return `<div class="layout-thumb" data-slot="${n}">
      <button type="button" class="scene-slot-switch" data-scene-slot="${n}" aria-pressed="${selected}" aria-label="${escapeHTML(sceneThumbAria(n))}" ${selected ? 'disabled' : ''}>
        <span class="scene-thumb-row">
          ${sceneThumbHTML(n)}
          <span class="scene-slot-label"><span class="scene-slot-name">${sceneName(n)}</span><span class="scene-slot-state">${sceneSlotState(n)}</span></span>
        </span>
        <span class="scene-badges">${sceneBadgesHTML(n)}</span>
        ${pinned ? '<span class="pin-badge">PIN</span>' : ''}
      </button>
      <span class="thumb-actions">
        <button type="button" class="scene-slot-save" data-save-scene-slot="${n}" aria-label="Save the selected scene into ${sceneName(n)}">Save here</button>
        <button type="button" class="scene-slot-show" data-show-slot="${n}" aria-label="${escapeHTML(showLabel)}">Show</button>
        ${retry}
      </span>
    </div>`;
  }).join('');
  const prompt = pendingSceneSlot ? `<div class="scene-slot-prompt" role="alertdialog" aria-label="Unsaved changes before switching scenes">
      <span>Unsaved changes in ${sceneName(selectedSlot())}. Keep them before switching to ${sceneName(pendingSceneSlot)}?</span>
      <div class="scene-slot-prompt-buttons">
        <button id="slotSaveAndSwitch" type="button" data-pending-scene-slot="${pendingSceneSlot}">Save and switch</button>
        <button id="slotDiscardAndSwitch" type="button" data-pending-scene-slot="${pendingSceneSlot}">Discard and switch</button>
        <button id="slotStay" type="button">Stay</button>
      </div>
    </div>` : '';
  return `<div class="layout-control" role="group" aria-label="Scenes">${thumbs}</div>${prompt}`;
}

// A rail action is remembered by the data attribute it carries, so a rebuild
// can put keyboard focus back on it.
function railFocusSelector(el) {
  // The rail is rebuilt from scratch, so a focused rail action (Retry, Show,
  // Save here, a prompt button) is remembered by its own data attribute and
  // re-focused afterwards; losing focus mid-typing would drop keyboard users
  // out of the rail on every draft patch.
  const attrs = ['sceneSlot', 'saveSceneSlot', 'showSlot', 'retryThumb', 'pendingSceneSlot'];
  for (const key of attrs) {
    if (el.dataset && el.dataset[key]) {
      const attr = `data-${key.replace(/[A-Z]/g, c => `-${c.toLowerCase()}`)}`;
      return `[${attr}="${el.dataset[key]}"]`;
    }
  }
  return el.id ? `#${el.id}` : null;
}

// A thumbnail arriving (or failing) patches only the rail, so it never
// rebuilds the form or the canvas under the owner's cursor.
function patchSceneRail() {
  const shell = document.querySelector('.rail-shell');
  if (!shell) return;
  const active = document.activeElement;
  const restore = active && shell.contains(active) ? railFocusSelector(active) : null;
  shell.innerHTML = sceneSlotsHTML();
  wireSceneRail();
  if (restore) {
    const next = shell.querySelector(restore);
    if (next && !next.disabled) next.focus();
  }
}

function requestSceneSlot(n) {
  if (!scene || n === selectedSlot()) return;
  // The server refuses a dirty switch so the choice is visible; the client
  // asks first. Selection is editor-only: it never shows, never stops video,
  // and never touches the fallback slot or the sender.
  if (dirty) {
    pendingSceneSlot = n;
    render();
    return;
  }
  sendOp({ type: 'selectSceneSlot', slot: n });
}

// Edit/Live: a client-only view switch (contract point 2).
function modeSwitchHTML() {
  const button = (value, label) =>
    `<button type="button" data-mode="${value}" aria-pressed="${mode === value}">${label}</button>`;
  return `<div class="mode-switch" role="group" aria-label="Preview mode">${button('edit', 'Edit')}${button('live', 'Live')}</div>`;
}

function setMode(next) {
  if (next !== 'edit' && next !== 'live') return;
  if (mode === next) return;
  mode = next;
  // A view switch patches only what the mode changes. A full render() would
  // rebuild the settings form, and removing a focused field fires its change
  // event, so the switch would commit a half-typed value: a mode switch sends
  // nothing and edits nothing (contract point 2).
  document.querySelectorAll('.mode-switch [data-mode]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
  });
  patchModeNote();
  reconcilePreview();
  patchPreviewState();
  const interaction = document.getElementById('canvasInteraction');
  if (interaction) interaction.outerHTML = canvasInteractionHTML();
  wireCanvasInteraction();
  patchPreview();
}

function liveReasonText() {
  if (agentNoticeShowing()) return 'an agent is waiting; the notice is on the panel';
  if (videoOutputActive()) return 'a video is playing; the scene underneath is paused';
  switch (displayInfo.tier) {
    case 'manual-override': return 'manual override until you resume automation';
    case 'rule-match': return 'an automation rule chose this scene';
    case 'active-slot': return 'no rule matched; this is the fallback scene';
    default: return 'the cause has not been reported yet';
  }
}

function modeNoteHTML() {
  if (mode === 'live') {
    const where = displayedSlot() ? sceneName(displayedSlot()) : 'no scene yet';
    const failure = displayInfo.last_render_error
      ? ` &middot; Live render failed: ${escapeHTML(displayInfo.last_render_error.message || 'unknown error')}`
      : '';
    return `<div class="mode-note" data-mode="live">
      <span class="mode-label">Live panel output</span>
      <span class="mode-detail">${escapeHTML(where)} &middot; ${escapeHTML(liveReasonText())}${failure}</span>
    </div>`;
  }
  const detail = dirty
    ? 'Unsaved draft &middot; Show on display uses the saved version'
    : 'Saved composition &middot; edits stay in this preview until Save';
  return `<div class="mode-note" data-mode="edit">
    <span class="mode-label">Edit preview</span>
    <span class="mode-detail">${sceneName(selectedSlot())} &middot; ${detail}</span>
  </div>`;
}

function patchModeNote() {
  const note = document.querySelector('.mode-note');
  if (note) note.outerHTML = modeNoteHTML();
}

// The ladder tier alone, as the bar and the Live note name it. The visible
// output can outrank the tier (see `outputTruth`), so callers that describe
// the output use that instead.
function causeLabel() {
  switch (displayInfo.tier) {
    case 'agent-waiting': return 'Agent waiting';
    case 'manual-override': return 'Manual override';
    case 'rule-match': return 'Automation rule';
    case 'active-slot': return 'Automation';
    default: return 'Cause unknown';
  }
}

// One decision for the bar's heading and cause, in output order: the agent
// notice outranks the tier (it is the visible output, and the ladder puts it
// above manual override, so a tier recorded before the notice arrived must
// not read "Manual override" under an "Underlying scene" heading), a playing
// video outranks the scene it covers, and otherwise the ladder's tier
// decides. A ladder that has reported no slot is stated as unknown rather
// than given an "On display" heading with no scene behind it.
function outputTruth() {
  const slot = displayedSlot();
  if (!slot) return { kind: 'unknown', heading: 'Display unknown', cause: 'Cause unknown', scene: '' };
  if (agentNoticeShowing()) {
    return { kind: 'interrupt', heading: 'Underlying scene', cause: 'Agent waiting', scene: sceneName(slot) };
  }
  if (videoOutputActive()) {
    return { kind: 'video', heading: 'Underlying scene', cause: 'Video playing', scene: sceneName(slot) };
  }
  return { kind: displayInfo.tier || 'unknown', heading: 'On display', cause: causeLabel(), scene: sceneName(slot) };
}

// A panel send is acknowledged about once a second while Studio is connected
// (SCENE_TICK_SECONDS is 1.0 and every publish delivers a frame), so an
// acknowledgment older than a few ticks is not current evidence of delivery.
const ACK_FRESH_SECONDS = 5;

function ackAgeSeconds(epoch) {
  return Math.max(0, Math.round(Date.now() / 1000 - epoch));
}

// What the runtime actually reports about delivery. A connected panel with no
// acknowledged frame is not a green claim, and neither is one whose last
// acknowledgment has gone stale: preview-only, stale and unknown never
// become "on the glass".
function deliveryTruth() {
  const state = device.state || 'unknown';
  if (state === 'connected') {
    if (!device.last_acknowledged_at_epoch) {
      return { state: 'connected', device: 'Panel connected', frame: 'No frame acknowledged yet' };
    }
    const frame = `Last acknowledged frame ${clockLabel(device.last_acknowledged_at_epoch)}`;
    const age = ackAgeSeconds(device.last_acknowledged_at_epoch);
    if (age <= ACK_FRESH_SECONDS) return { state: 'connected', device: 'Panel connected', frame };
    return {
      state: 'stale', device: 'Panel connected',
      frame: `${frame} (${age}s ago)`,
    };
  }
  if (state === 'preview-only') {
    return { state: 'preview-only', device: 'Preview only', frame: 'Not sent to a panel' };
  }
  if (state === 'error') {
    return { state: 'error', device: device.message || 'Panel error', frame: 'Delivery unknown' };
  }
  return { state: 'unknown', device: 'Panel status unknown', frame: 'Delivery unknown' };
}

function deliveryColor(state) {
  return {
    connected: '#34c759', stale: '#c97a00', 'preview-only': '#86868b', error: '#ff3b30',
  }[state] || '#c97a00';
}

function truthBarHTML() {
  const output = outputTruth();
  const delivery = deliveryTruth();
  return `<footer class="truth-bar" data-delivery="${delivery.state}" aria-label="Runtime truth">
    <span class="truth-display"><strong>${escapeHTML(output.heading)}</strong> <span class="truth-scene">${escapeHTML(output.scene)}</span></span>
    <span class="truth-cause" data-cause="${escapeHTML(output.kind)}">${escapeHTML(output.cause)}</span>
    <span class="truth-device"><span class="dot" style="background:${deliveryColor(delivery.state)}"></span><span class="truth-device-text">${escapeHTML(delivery.device)}</span></span>
    <span class="truth-frame">${escapeHTML(delivery.frame)}</span>
    <button id="truthSystem" type="button">System details</button>
    <button id="truthWhy" type="button">Why this is showing</button>
  </footer>`;
}

function wireTruthBar() {
  const button = document.getElementById('truthWhy');
  if (button) button.onclick = () => openWhy();
  const system = document.getElementById('truthSystem');
  if (system) system.onclick = () => gotoSystem();
}

function patchTruthBar() {
  const bar = document.querySelector('.truth-bar');
  if (!bar) return;
  // Keep focus on the bar's own button across the swap: the tick patches the
  // bar while the owner may be reading it from the keyboard.
  const focused = bar.contains(document.activeElement) ? document.activeElement.id : null;
  bar.outerHTML = truthBarHTML();
  wireTruthBar();
  if (focused) document.getElementById(focused)?.focus();
}

// What the bar currently shows, as one comparable string. A device-only
// message (a new acknowledged frame with no tier change) changes this even
// when `displayChanged` is false, and the age of the last acknowledgment
// ticks with it, so a stale claim turns amber on its own. Comparing the
// rendered text keeps a 30 fps video broadcast from rebuilding the bar.
let truthSignature = null;

function truthSignatureNow() {
  const output = outputTruth();
  const delivery = deliveryTruth();
  return JSON.stringify([
    output.heading, output.scene, output.cause, output.kind,
    delivery.state, delivery.device, delivery.frame,
  ]);
}

function syncTruthBar() {
  const next = truthSignatureNow();
  if (next === truthSignature) return;
  truthSignature = next;
  patchTruthBar();
}

// U9 manual override, restyled by U22 as a slim banner over the canvas card.
// Kept as its own function so U13's strip slots in the same way.
function overrideStripHTML() {
  if (!displayInfo.override) return '';
  const pinned = displayedSlot() ? sceneName(displayedSlot()) : 'a scene';
  return `<div class="override-strip" role="status" aria-label="Manual override active">
    <span class="override-strip-text">Manual override &mdash; ${pinned} stays on the display until you resume automation</span>
    <button id="resumeAutomation" type="button">Resume automation</button>
  </div>`;
}

function wireSceneRail() {
  document.querySelectorAll('.scene-slot-switch').forEach(button => {
    button.onclick = () => requestSceneSlot(+button.dataset.sceneSlot);
  });
  document.querySelectorAll('.scene-slot-save').forEach(button => {
    button.onclick = () => sendOp({ type: 'saveSceneToSlot', slot: +button.dataset.saveSceneSlot });
  });
  // Show pins the slot directly (U9): it never routes through
  // requestSceneSlot's dirty prompt, so pinning works with a dirty draft. It
  // shows the slot's saved version; a draft is never shown.
  document.querySelectorAll('.scene-slot-show').forEach(button => {
    button.onclick = () => sendOp({ type: 'showSlot', slot: +button.dataset.showSlot });
  });
  document.querySelectorAll('.scene-thumb-retry').forEach(button => {
    button.onclick = () => retryThumbnail(+button.dataset.retryThumb);
  });
  const resumeAutomation = document.getElementById('resumeAutomation');
  if (resumeAutomation) resumeAutomation.onclick = () => sendOp({ type: 'resumeAutomation' });
  const saveAndSwitch = document.getElementById('slotSaveAndSwitch');
  if (saveAndSwitch) saveAndSwitch.onclick = () => {
    pendingSceneSlot = null;
    sendOp({ type: 'saveScene' });
    sendOp({ type: 'selectSceneSlot', slot: +saveAndSwitch.dataset.pendingSceneSlot });
  };
  const discardAndSwitch = document.getElementById('slotDiscardAndSwitch');
  if (discardAndSwitch) discardAndSwitch.onclick = () => {
    pendingSceneSlot = null;
    sendOp({ type: 'discardScene' });
    sendOp({ type: 'selectSceneSlot', slot: +discardAndSwitch.dataset.pendingSceneSlot });
  };
  const stay = document.getElementById('slotStay');
  if (stay) stay.onclick = () => {
    pendingSceneSlot = null;
    render();
  };
}
