// system.js: System space.
// Shared scope with the other editor files; see README.md.

// --- S09: the System space --------------------------------------------------
// Read-only. Every claim comes from what the page already holds: the device
// payload (state, message, last acknowledged epoch), display.last_render_error,
// the video payload, the live payload, the last preview frame this page
// received, and the websocket itself. The runtime reports no panel identity,
// send duration, plugin list or log, so those read as unavailable. Nothing
// here claims what the physical panel shows.
function systemStageHTML(name, title, state, claim, evidence) {
  return `<li class="system-stage" data-stage="${name}" data-stage-state="${state}">
    <h3>${escapeHTML(title)}</h3><span class="system-state">${escapeHTML(SYSTEM_STATE_LABELS[state] || state)}</span>
    <p class="system-claim">${escapeHTML(claim)}</p><p class="system-evidence">Evidence: ${escapeHTML(evidence)}</p></li>`;
}
const SYSTEM_STATE_LABELS = {
  ok: 'Reported', attached: 'Sender attached', attempting: 'Connecting',
  retrying: 'Retrying', none: 'Not applicable', error: 'Failed', stale: 'Out of date',
  retained: 'Old frame', unobservable: 'Not observable', unknown: 'Unknown',
};

function systemStages() {
  const stages = [];
  const nowS = Date.now() / 1000;
  // 1. Browser preview.
  let previewState; let previewClaim;
  if (editsPaused()) { previewState = 'error'; previewClaim = 'The connection to the runtime dropped, so this page’s preview is frozen until it reconnects.'; }
  else if (lastPreviewAt === null) { previewState = 'unknown'; previewClaim = 'This page has not received a preview frame yet.'; }
  else { previewState = 'ok'; previewClaim = `This page received a preview frame at ${clockLabel(lastPreviewAt)}.`; }
  stages.push(systemStageHTML('preview', 'Browser preview', previewState,
    `${previewClaim} A browser preview is not delivery to the panel.`, 'this page’s websocket to the runtime'));
  // 2. Rendered frame.
  const failure = displayInfo.last_render_error;
  if (failure) {
    stages.push(systemStageHTML('render', 'Rendered frame', 'error',
      `The renderer failed ${failure.at_epoch ? `at ${clockLabel(failure.at_epoch)}` : 'at an unreported time'}: ${failure.message || 'unknown error'}. No new frame was rendered, so any earlier frame is not new output.`,
      'runtime display.last_render_error'));
  } else {
    stages.push(systemStageHTML('render', 'Rendered frame', 'ok', 'No render failure is reported.', 'runtime display.last_render_error (absent)'));
  }
  // 3. Send attempt and 4. Sender acknowledgment.
  const ackAt = device.last_acknowledged_at_epoch;
  const ackText = ackAt ? `${clockLabel(ackAt)}, ${ackAgeSeconds(ackAt)}s ago` : null;
  if (device.state === 'preview-only') {
    stages.push(systemStageHTML('send', 'Send attempt', 'none', 'Preview only: no panel is attached in this run, so nothing is sent.', 'runtime device.state'));
    stages.push(systemStageHTML('ack', 'Sender acknowledgment', 'none', 'Not applicable: there is no sender to acknowledge.', 'runtime device.state'));
  } else if (device.state === 'connected') {
    stages.push(systemStageHTML('send', 'Send attempt', 'attached',
      'A panel sender is attached. Studio is designed to hand it a frame about once a second; individual attempts are not reported, only their outcomes (see the acknowledgment below).', 'runtime device.state; the cadence is from Studio\u2019s design, not a measurement'));
    if (!ackAt) stages.push(systemStageHTML('ack', 'Sender acknowledgment', 'none', 'No frame has been acknowledged yet.', 'runtime device.last_acknowledged_at_epoch (empty)'));
    else if (ackAgeSeconds(ackAt) <= ACK_FRESH_SECONDS) stages.push(systemStageHTML('ack', 'Sender acknowledgment', 'ok', `The sender last acknowledged a frame at ${ackText}.`, 'runtime device.last_acknowledged_at_epoch'));
    else stages.push(systemStageHTML('ack', 'Sender acknowledgment', 'stale', `The sender last acknowledged a frame at ${ackText}. That is not current evidence of delivery.`, 'runtime device.last_acknowledged_at_epoch'));
  } else if (device.state === 'error') {
    stages.push(systemStageHTML('send', 'Send attempt', 'error', `The last send failed: ${device.message || 'no reason given'}.`, 'runtime device.message'));
    stages.push(systemStageHTML('ack', 'Sender acknowledgment', 'retained', ackAt
      ? `The last acknowledged frame was at ${ackText}, before the failure. The panel may still hold that old frame; it is not a new success.`
      : 'No frame was ever acknowledged.', 'runtime device.last_acknowledged_at_epoch'));
  } else if (device.state === 'connecting' || device.state === 'retrying') {
    const retrying = device.state === 'retrying';
    stages.push(systemStageHTML('send', 'Send attempt', retrying ? 'retrying' : 'attempting',
      device.message || (retrying ? 'Studio will retry in the background.' : 'Studio is waiting for the panel connection.'),
      'runtime device.state and device.message'));
    stages.push(systemStageHTML('ack', 'Sender acknowledgment', ackAt ? 'retained' : 'none', ackAt
      ? `The last acknowledged frame was at ${ackText}; connection recovery still needs a fresh acknowledgment.`
      : 'No frame has been acknowledged yet.', 'runtime device.last_acknowledged_at_epoch'));
  } else {
    stages.push(systemStageHTML('send', 'Send attempt', 'unknown', 'The runtime reported no device state.', 'runtime device.state (absent)'));
    stages.push(systemStageHTML('ack', 'Sender acknowledgment', 'unknown', 'Delivery is unknown.', 'runtime device.state (absent)'));
  }
  // 5. Physical glass.
  stages.push(systemStageHTML('glass', 'On the glass', 'unobservable',
    'Studio cannot see the panel. Only you can confirm what is on the glass, and nothing on this page claims it.', 'none: owner observation only'));
  return stages.join('');
}

function systemFactHTML(name, label, state, text) {
  return `<div class="system-fact" data-fact="${name}" data-fact-state="${state}"><dt>${escapeHTML(label)}</dt><dd>${escapeHTML(text)}</dd></div>`;
}

const CONNECTION_FACTS = {
  connecting: 'Connecting: waiting for Studio to answer.',
  online: 'Connected: this page is receiving updates.',
  reconnecting: 'Reconnecting: Studio is not answering. This page retries every few seconds and catches up by itself; no reload is needed. Changes are not sent meanwhile.',
  'catching-up': 'Reconnected: loading Studio’s current scene before changes can be sent again.',
};

function systemFacts() {
  const facts = [];
  facts.push(systemFactHTML('identity', 'Panel identity', 'unavailable', 'Not reported by the runtime.'));
  const connection = {
    connected: 'Acknowledged output', connecting: 'Connecting',
    retrying: device.message || 'Retrying', 'preview-only': 'No panel (preview only)',
    error: `Error: ${device.message || 'no reason given'}`,
  }[device.state] || 'Unknown';
  facts.push(systemFactHTML('panel', 'Panel connection', device.state || 'unknown', connection));
  const canvas = scene?.canvas || { width: 1280, height: 480 };
  facts.push(systemFactHTML('output', 'Output size', 'known', `Studio renders ${canvas.width} × ${canvas.height}. This is Studio’s output size, not a reading from the panel.`));
  facts.push(systemFactHTML('send-time', 'Send time', 'unavailable', 'Not reported. The runtime reports acknowledgment times, not how long a send took.'));
  facts.push(systemFactHTML('live', 'Live animation', live.active ? 'active' : 'off',
    live.active ? `On: ${Number(live.measured_fps || 0).toFixed(1)} of ${live.target_fps} frames per second acknowledged.` : 'Off.'));
  const playing = video.state === 'playing' || video.state === 'starting';
  const playback = playing
    ? `Video ${video.state}${video.filename ? ` (${video.filename})` : ''}: it has taken over the display from the scenes.`
    : video.state === 'error' ? `Video failed: ${video.message || 'no reason given'}. The scenes control the display.` : 'Stopped. The scenes control the display.';
  facts.push(systemFactHTML('playback', 'Playback', playing ? 'playing' : (video.state === 'error' ? 'error' : 'stopped'), playback));
  const link = connectionState();
  facts.push(systemFactHTML('connection', 'Runtime connection', link, CONNECTION_FACTS[link]));
  facts.push(systemFactHTML('plugins', 'Plugins', 'unavailable', 'Not reported. The runtime has no plugin list, and Studio does not manage plugins.'));
  facts.push(systemFactHTML('logs', 'Logs', 'unavailable', 'Not reported. Studio does not expose the runtime log; the failures above are all it reports.'));
  return facts.join('');
}

function systemViewHTML() {
  return `<main class="behavior-view system-view" aria-label="System">
    <div class="behavior-inner" data-space-view="system">
      <h1 id="systemHeading" tabindex="-1">System</h1>
      <p class="behavior-lede">How a frame gets from the runtime to the panel, and what Studio can and cannot know about it.</p>
      <section aria-labelledby="sys-path"><h2 id="sys-path">Delivery path</h2><ol class="system-stages">${systemStages()}</ol></section>
      <section aria-labelledby="sys-runtime"><h2 id="sys-runtime">Panel and runtime</h2><dl class="system-facts">${systemFacts()}</dl></section>
      <p class="behavior-note">Advanced settings stay in the gear menu under Advanced, and the display decision is explained in Behavior.</p>
    </div>
  </main>`;
}

function gotoSystem() {
  whyDrawerOpen = false;
  inspectorOpen = false;
  if (activeSpace !== 'system') setSpace('system'); else render();
  document.getElementById('systemHeading')?.focus();
}

// Only the stage list and the fact list change on a tick; patching them in
// place (and only when their markup changed) keeps focus, scroll and
// selection where the reader left them.
function patchSystem() {
  if (activeSpace !== 'system') return;
  const stages = document.querySelector('.system-stages');
  const facts = document.querySelector('.system-facts');
  if (!stages || !facts) return;
  const nextStages = systemStages();
  const nextFacts = systemFacts();
  if (stages.innerHTML !== nextStages) stages.innerHTML = nextStages;
  if (facts.innerHTML !== nextFacts) facts.innerHTML = nextFacts;
}

// Acknowledgment ages tick; keep an open System page honest between messages.
setInterval(patchSystem, 1000);
