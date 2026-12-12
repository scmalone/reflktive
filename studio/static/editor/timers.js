// timers.js: Timer Start/Pause/Reset controls.
// Shared scope with the other editor files; see README.md.

// --- Timer controls (U23) ----------------------------------------------------
// Start/Pause/Reset for a selected timer half, shaped like the media
// Play/Stop field. Each sends `timerControl` for that region; the server's
// `timers` payload decides which buttons are enabled.

function timerStatuses(payload) {
  const out = {};
  Object.keys(payload || {}).forEach(key => { out[key] = payload[key].status; });
  return out;
}

function timerButtonStates(i) {
  // A timer that exists only in the draft has no runtime controls until it is
  // saved: Live derives timer configs from saved scenes only (S01-state), so
  // an unsaved new timer is preview-only.
  if (!timers[String(i)]) {
    return { timerStart: true, timerPause: true, timerReset: true };
  }
  const status = (timers[String(i)] || {}).status || 'idle';
  return {
    timerStart: !['idle', 'paused', 'done'].includes(status),
    timerPause: status !== 'running',
    timerReset: status === 'idle',
  };
}

function timerFieldsHTML(i) {
  const disabled = timerButtonStates(i);
  const button = (id, text) => `<button id="${id}" type="button" ${disabled[id] ? 'disabled' : ''}>${text}</button>`;
  const unsaved = timers[String(i)]
    ? ''
    : '<div class="timer-unsaved">Save this timer to use Start, Pause and Reset</div>';
  return `<div class="field timer-buttons" data-timer-region="${i}">${button('timerStart', 'Start')}${button('timerPause', 'Pause')}${button('timerReset', 'Reset')}</div>${unsaved}`;
}

function patchTimerControls() {
  const field = document.querySelector('.timer-buttons[data-timer-region]');
  if (!field) return;
  const disabled = timerButtonStates(Number(field.dataset.timerRegion));
  Object.keys(disabled).forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = disabled[id];
  });
}

function wireTimerControls() {
  const field = document.querySelector('.timer-buttons[data-timer-region]');
  if (!field) return;
  const region = Number(field.dataset.timerRegion);
  [['timerStart', 'start'], ['timerPause', 'pause'], ['timerReset', 'reset']].forEach(([id, action]) => {
    const el = document.getElementById(id);
    if (el) el.onclick = () => sendOp({ type: 'timerControl', region, action });
  });
}
