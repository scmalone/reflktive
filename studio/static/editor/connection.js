// connection.js: The websocket to Studio: connect, liveness, reconnect, sendOp and applying server messages.
// Shared scope with the other editor files; see README.md.

let ws = null;
let normalReconnectTimer = null;
let wsGeneration = 0;
let wsLastMessageAt = 0;
let wsPingTimer = null;
let wsPingTimeout = null;
let wsPingNonce = null;
let wsPendingMutations = [];
let wsMutationUncertain = false;
let wsUnsavedDraftBeforeDisconnect = false;
const WS_LIVENESS_IDLE_MS = 10000;
const WS_LIVENESS_TIMEOUT_MS = 5000;
const WS_RECONNECT_DELAY_MS = 2000;

// The page's link to Studio, as one named state. Ask here; never test the
// flags directly.
//   connecting   first socket opening; nothing was lost yet
//   online       Studio's state applied; edits may be sent
//   reconnecting socket lost (close or missed ping); a new one opens every
//                WS_RECONNECT_DELAY_MS; edits are refused, input is kept
//   catching-up  new socket open, waiting for Studio's full state
//                (scene + display + compositionRevision) before edits resume
// Stored as two flags that always flip together: `wsClosed` (shared.js) and
// `normalReconciled` (normal-shell.js). transitionWsOffline sets both
// offline; the first full-state message sets both back. The gate scripts
// read them, so they stay.
function connectionState() {
  const open = ws !== null && ws.readyState === WebSocket.OPEN;
  if (!wsClosed && normalReconciled) return open ? 'online' : 'connecting';
  return open ? 'catching-up' : 'reconnecting';
}

// True while the page must not send a change: reconnecting or catching up.
function editsPaused() {
  return wsClosed || !normalReconciled;
}

function connectWs() {
  clearTimeout(normalReconnectTimer);
  normalReconnectTimer = null;
  const generation = ++wsGeneration;
  const socket = new WebSocket(`ws://${location.host}/ws`);
  ws = socket;
  wsLastMessageAt = Date.now();
  wsPingNonce = null;
  socket.onopen = () => {
    if (socket !== ws || generation !== wsGeneration) return;
    wsLastMessageAt = Date.now();
    startWsLiveness(socket, generation);
  };
  socket.onclose = () => {
    transitionWsOffline(socket, generation);
  };
  socket.onmessage = (event) => {
    if (socket !== ws || generation !== wsGeneration) return;
    const msg = JSON.parse(event.data);
    if (msg.type === 'connectionPong') {
      if (msg.nonce === wsPingNonce) {
        wsLastMessageAt = Date.now();
        clearTimeout(wsPingTimeout);
        wsPingTimeout = null;
        wsPingNonce = null;
      }
      return;
    }
    wsLastMessageAt = Date.now();
    clearTimeout(wsPingTimeout);
    wsPingTimeout = null;
    wsPingNonce = null;
    const authoritative = msg.scene && msg.display && msg.compositionRevision !== undefined;
    const reconcileUncertainMutation = authoritative && wsMutationUncertain;
    const lostAdvancedDraft = authoritative && wsUnsavedDraftBeforeDisconnect && msg.dirty === false;
    if (authoritative && !normalReconciled) {
      wsClosed = false;
      removeConnectionBanner();
    }
    applyMessage(msg);
    if (authoritative) acknowledgeWsMutations(msg);
    if (reconcileUncertainMutation) {
      wsMutationUncertain = false;
    }
    if (authoritative) wsUnsavedDraftBeforeDisconnect = false;
    if (lostAdvancedDraft || reconcileUncertainMutation) {
      const notice = recoveryNoticeText(lostAdvancedDraft, reconcileUncertainMutation);
      if (debugMode) showConnectionBanner(notice, 'Dismiss');
      else normalBanner = { message: notice, action: 'dismiss' };
    }
    if (msg.op === 'normalCommit' || msg.op === 'normalUndo') handleNormalReply(msg);
    // The truth bar follows every message, not only a `display` transition: a
    // device-only message (a fresh acknowledged frame, with no tier change) or
    // a video takeover must never leave the bar claiming the previous cause or
    // an old frame. `syncTruthBar` is a no-op when nothing it shows changed.
    syncTruthBar();
    patchSystem();
    reconcilePreview();
    patchPreviewState();
    if (!debugMode) {
      patchNormalStatus();
      patchNormalBanner();
    }
    if (debugMode && authoritative) patchConnectionControls();
  };
}

function stopWsLiveness() {
  clearInterval(wsPingTimer);
  clearTimeout(wsPingTimeout);
  wsPingTimer = null;
  wsPingTimeout = null;
  wsPingNonce = null;
}

function startWsLiveness(socket, generation) {
  stopWsLiveness();
  wsPingTimer = setInterval(() => {
    if (socket !== ws || generation !== wsGeneration || socket.readyState !== WebSocket.OPEN) return;
    if (wsPingNonce || Date.now() - wsLastMessageAt < WS_LIVENESS_IDLE_MS) return;
    const nonce = `${generation}:${Date.now()}`;
    wsPingNonce = nonce;
    try {
      socket.send(JSON.stringify({ type: 'connectionPing', nonce }));
    } catch (err) {
      markWsOffline(socket, generation);
      return;
    }
    wsPingTimeout = setTimeout(() => {
      if (socket !== ws || generation !== wsGeneration || wsPingNonce !== nonce) return;
      markWsOffline(socket, generation);
    }, WS_LIVENESS_TIMEOUT_MS);
  }, 1000);
}

function markWsOffline(socket, generation) {
  if (socket !== ws || generation !== wsGeneration) return;
  transitionWsOffline(socket, generation);
  try { socket.close(); } catch (err) { /* reconnect timer remains authoritative */ }
}

function transitionWsOffline(socket, generation) {
  if (socket !== ws || generation !== wsGeneration) return;
  const wasOffline = wsClosed && !normalReconciled;
  stopWsLiveness();
  wsClosed = true;
  normalReconciled = false;
  wsMutationUncertain = wsMutationUncertain || wsPendingMutations.length > 0;
  wsPendingMutations = [];
  wsUnsavedDraftBeforeDisconnect = wsUnsavedDraftBeforeDisconnect || dirty;
  if (!wasOffline) {
    if (!debugMode) {
      // Keep unfinished input visible. Do not replay commands; reconcile
      // from the initial payload when the runtime answers again.
      normalCommitInFlight = null;
      normalCommitQueue = [];
      normalStatus.pending = false;
      normalPendingDebugToggle = false;
      patchNormalConnection();
    } else {
      showConnectionBanner();
      patchConnectionControls();
    }
    patchSystem();
  }
  if (normalReconnectTimer !== null) return;
  normalReconnectTimer = setTimeout(() => {
    normalReconnectTimer = null;
    connectWs();
  }, WS_RECONNECT_DELAY_MS);
}

function acknowledgeWsMutations(msg) {
  if (!wsPendingMutations.length) return;
  const revision = Number.isInteger(msg.compositionRevision) ? msg.compositionRevision : null;
  const dirtyChanged = typeof msg.dirty === 'boolean' && msg.dirty !== undefined;
  const index = wsPendingMutations.findIndex(pending => {
    if (pending.kind === 'normal') {
      return (msg.op === 'normalCommit' || msg.op === 'normalUndo') && msg.opId === pending.opId;
    }
    if (msg.op === pending.type && msg.error) return true;
    if (revision !== null && revision > pending.baseRevision) return true;
    if (dirtyChanged && pending.baseDirty && msg.dirty === false
      && ['saveScene', 'discardScene'].includes(pending.type)) return true;
    if (pending.type === 'selectSceneSlot' && msg.sceneSlots
      && msg.sceneSlots.selected !== pending.baseSelectedSlot) return true;
    return false;
  });
  if (index >= 0) wsPendingMutations.splice(index, 1);
}

function recoveryNoticeText(lostDraft, uncertainMutation) {
  const notices = [];
  if (lostDraft) notices.push('Studio restored the saved scene. Advanced changes that were not saved before the disconnect are unavailable.');
  if (uncertainMutation) notices.push('Studio’s current scene is shown. Review it before retrying the last change.');
  return `Reconnected. ${notices.join(' ')}`;
}

function removeConnectionBanner() {
  document.getElementById('connBanner')?.remove();
}

function patchConnectionControls() {
  const paused = editsPaused();
  document.body.classList.toggle('connection-offline', paused);
  document.querySelectorAll('button, select, input[type="checkbox"], input[type="radio"]').forEach(el => {
    if (el.id === 'debugSwitch' || el.id === 'connReload' || el.dataset.connectionSafe === '1') return;
    if (paused) {
      if (el.dataset.wsWasDisabled === undefined) el.dataset.wsWasDisabled = el.disabled ? '1' : '0';
      el.disabled = true;
    } else if (el.dataset.wsWasDisabled !== undefined) {
      el.disabled = el.dataset.wsWasDisabled === '1';
      delete el.dataset.wsWasDisabled;
    }
  });
}

// A Studio restart closes every open page's websocket. In Debug, say so in
// words and bring the page back by itself once the runtime answers. Normal
// mode keeps its input and reconnects in place.
function showConnectionBanner(message = 'Lost the connection to Studio, so edits cannot be sent. Reconnecting when Studio answers.', buttonLabel = 'Reload') {
  if (document.getElementById('connBanner')) return;
  const banner = document.createElement('div');
  banner.id = 'connBanner';
  banner.className = 'conn-banner';
  banner.setAttribute('role', 'alert');
  banner.innerHTML = `<span>${escapeHTML(message)}</span><button type="button" id="connReload" data-connection-safe="1">${escapeHTML(buttonLabel)}</button>`;
  document.body.prepend(banner);
  document.getElementById('connReload').onclick = buttonLabel === 'Reload' ? () => location.reload() : removeConnectionBanner;
}

function sendOp(op) {
  if (editsPaused()) {
    if (!debugMode) {
      normalBanner = { message: 'Studio is offline. This change was not sent; review it and retry after the editor reconnects.', action: 'dismiss' };
      patchNormalBanner();
    } else {
      showConnectionBanner();
    }
    return;
  }
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    if (!debugMode) {
      normalBanner = { message: 'Reconnecting to Studio. This change was not sent.', action: 'dismiss' };
      patchNormalBanner();
    } else {
      showConnectionBanner();
    }
    return;
  }
  wsPendingMutations.push({
    kind: 'advanced', type: op.type, baseRevision: normalRevision,
    baseDirty: dirty, baseSelectedSlot: sceneSlots.selected,
  });
  ws.send(JSON.stringify(op));
}

function applyMessage(msg) {
  const incomingRevision = msg.compositionRevision;
  const staleState = normalReconciled && incomingRevision !== undefined && incomingRevision < normalRevision;
  if (incomingRevision !== undefined && incomingRevision > normalRevision) {
    normalRevision = incomingRevision;
  }
  if (staleState) {
    // A newer accepted revision already reached this page. Do not let a
    // slower broadcast or render overwrite it.
    if (!debugMode) { patchNormalStatus(); patchNormalBanner(); }
    return;
  }
  if (msg.history) normalHistory = msg.history;
  if (msg.scene && msg.display && msg.compositionRevision !== undefined) {
    normalReconciled = true;
  }
  if (msg.error && msg.op !== 'normalCommit' && msg.op !== 'normalUndo') {
    routeOpError(msg);
    return;
  }
  if (msg.scene) {
    scene = msg.scene;
    reconcileSettingCommits();
  }
  if (typeof msg.dirty === 'boolean') dirty = msg.dirty;
  if (debugExitPending && msg.dirty === false) {
    debugExitPending = null;
    debugMode = false;
    persistDebugPreference(false);
    normalShellKeyValue = null;
    render();
  }
  if (msg.sceneSlots) {
    sceneSlots = msg.sceneSlots;
    // Saved-scene thumbnails are a Debug-only surface. Normal mode uses the
    // shelf renders and must not fetch a thumbnail on every state message.
    if (debugMode) syncThumbnails();
  }
  if (msg.video) video = msg.video;
  if (msg.device) device = msg.device;
  if (msg.live) {
    live = msg.live;
    const line = document.getElementById('live-status');
    if (line) line.textContent = liveStatusText();
  }
  // A timer status change patches only the rail's timer buttons (U23), so
  // the one-second tick never rebuilds them or the settings form.
  if (msg.timers) {
    const statusChanged = JSON.stringify(timerStatuses(msg.timers)) !== JSON.stringify(timerStatuses(timers));
    timers = msg.timers;
    if (statusChanged) patchTimerControls();
  }
  // One mirrored state var for the server's `display` payload:
  // { tier, slot, override, interrupt, toast }, with two independent
  // reactions. A Show pin lands on a tick-shaped publish (fresh preview, no
  // video key), which would otherwise only patch the image and leave the
  // pinned strip stale (U9): note a transition of the fields the strip shows;
  // render() below rebuilds the rail when it happens (pure tier changes
  // render nothing new). An interrupt/toast transition must also be visible
  // immediately (U13): updateInterruptSlot patches the rail surgically.
  let displayChanged = false;
  if (msg.display) {
    displayChanged =
      msg.display.override !== displayInfo.override || msg.display.slot !== displayInfo.slot ||
      msg.display.tier !== displayInfo.tier ||
      JSON.stringify(msg.display.alerts) !== JSON.stringify(displayInfo.alerts);
    displayInfo = msg.display;
    const interruptChanged = interruptStateChanged();
    if (interruptChanged) updateInterruptSlot();
    if (displayChanged || interruptChanged || whyDrawerOpen || activeSpace === 'behavior' || activeSpace === 'sources') refreshWhy();
  }
  // Stop, a playback error, and any scene edit all discard the staged clip
  // server-side; the picker must ask for a fresh selection.
  if (msg.video && (msg.video.state === 'stopped' || msg.video.state === 'error')) staged = null;
  if (msg.preview_b64) {
    liveSrc = `data:${msg.preview_mime || 'image/png'};base64,` + msg.preview_b64;
    lastPreviewAt = Date.now() / 1000;
  }
  if ('editor_preview_error' in msg || msg.editor_preview_b64) {
    editorSeen = true;
    editorError = msg.editor_preview_error || null;
    editorPreviewRevision = msg.editor_preview_revision ?? null;
    editorPreviewPending = msg.editor_preview_pending === true;
    // A failed editor render never leaves the previous draft image on show as
    // if it were current.
    editorSrc = msg.editor_preview_b64
      ? `data:${msg.editor_preview_mime || 'image/png'};base64,` + msg.editor_preview_b64
      : null;
    if (editorSrc && editorPreviewRevision === normalRevision) editorPreviewShape = normalPreviewShape();
    // An editor-only message touches the canvas image and nothing else.
    if (!msg.scene) {
      patchPreview();
      if (!debugMode) syncNormalMessage(msg);
      return;
    }
  }
  if (!debugMode) {
    syncNormalMessage(msg);
    return;
  }
  // The one-second scene tick carries only a fresh preview, not a control
  // state transition. Rebuilding the form here can detach a file input while
  // its change event is staging a clip, losing the user's selection.
  if (msg.preview_b64 && !msg.video) {
    patchPreview();
    // The one exception to patch-only: an override transition must show the
    // strip now, not a second later. Typing still wins (no rebuild while a
    // settings control has focus).
    if (displayChanged && !focusedSettingControl()) render();
    return;
  }
  // A 30 fps playback frame must update the image, not rebuild the controls.
  // Replacing the Stop button just as the user clicks it loses the action.
  if (msg.video?.state === 'playing' && msg.preview_b64) {
    patchPreview();
    return;
  }
  // Typing must never be interrupted by the once-a-second scene redraw:
  // while a settings control has focus, keep the DOM untouched and patch
  // only the preview image, which keeps ticking every second.
  if (focusedSettingControl()) {
    patchPreview();
    patchDraftButtons();
    return;
  }
  render();
}

function routeOpError(msg) {
  if (debugExitPending === msg.op) {
    debugExitPending = null;
    showDebugExitDialog(msg.error);
    return;
  }
  if (msg.op === 'setRegionFallback') {
    // v1 has no dedicated error surface for the fallback select: log the
    // rejection and rebuild from the scene, which reverts the select to the
    // scene's actual value.
    console.error('op rejected:', msg.error);
    render();
    return;
  }
  if (msg.op === 'setWidgetSetting') {
    // The settings form's own rejection: show it beside the field that sent
    // it and leave the video field alone.
    const commit = pendingSettingOps.shift();
    if (commit) setSettingError(commit.region, commit.key, msg.error, commit.value);
    return;
  }
  if (msg.op === 'dismissInterrupt') {
    // The server refused the dismissal (not dismissible, or the waiting
    // already cleared); the strip keeps following the server's state.
    console.error('op rejected:', msg.error);
    render();
    return;
  }
  console.error('op rejected:', msg.error);
  staged = null;
  video = { ...video, state: 'error', message: msg.error };
  render();
}
