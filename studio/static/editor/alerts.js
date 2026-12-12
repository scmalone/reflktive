// alerts.js: Agent interrupt strip.
// Shared scope with the other editor files; see README.md.

// --- Agent interrupt strip (U13) -------------------------------------------
// While an agent session waits on input, the rail shows a strip naming it
// with a Dismiss control (hidden when the server says the notice is not
// dismissible). All additions stay in the functions of this section plus one
// rail insertion point in shellHTML.
//
// The strip updates surgically, not through a full render(): the one-second
// tick takes the preview-only path in ws.onmessage (which exists so tick
// redraws cannot rebuild the video controls), and an interrupt or toast
// transition must still be visible immediately.

let lastInterruptActive = null;
let lastToastActive = null;

function interruptStateChanged() {
  const interrupt = displayInfo && displayInfo.interrupt;
  const toast = displayInfo && displayInfo.toast;
  const active = interrupt ? interrupt.active : false;
  const toastActive = toast ? toast.active : false;
  const changed = active !== lastInterruptActive || toastActive !== lastToastActive;
  lastInterruptActive = active;
  lastToastActive = toastActive;
  return changed;
}

function updateInterruptSlot() {
  const slot = document.getElementById('interruptSlot');
  if (!slot) return;
  slot.innerHTML = interruptStripHTML();
  wireInterruptStrip();
  refreshInterruptNames();
}

function refreshInterruptNames() {
  const interrupt = displayInfo && displayInfo.interrupt;
  if (!interrupt || !interrupt.active || !interrupt.source) return;
  if (interruptNames[interrupt.source] || interruptNamesPending) return;
  interruptNamesPending = true;
  fetch('/sources').then(response => {
    if (!response.ok) throw new Error(`status ${response.status}`);
    return response.json();
  }).then(payload => {
    Object.entries(payload.sources || {}).forEach(([id, snapshot]) => {
      const name = snapshot.data && snapshot.data.session_name;
      if (name) interruptNames[id] = name;
    });
    interruptNamesPending = false;
    updateInterruptSlot();
  }).catch(() => {
    interruptNamesPending = false;
  });
}

function interruptStripHTML() {
  const interrupt = displayInfo && displayInfo.interrupt;
  if (!interrupt || !interrupt.active) return '';
  const name = interruptNames[interrupt.source] || 'an agent session';
  const button = interrupt.dismissible
    ? '<button id="dismissInterrupt" type="button">Dismiss</button>'
    : '';
  return `<div class="interrupt-strip" data-interrupt-source="${escapeHTML(interrupt.source || '')}">` +
    `<span class="interrupt-strip-text">Agent needs input — ${escapeHTML(name)}</span>${button}</div>`;
}

function wireInterruptStrip() {
  const button = document.getElementById('dismissInterrupt');
  if (button) button.onclick = () => {
    const interrupt = displayInfo && displayInfo.interrupt;
    if (interrupt && interrupt.source) sendOp({ type: 'dismissInterrupt', source: interrupt.source });
  };
}
