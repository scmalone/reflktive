const WIDGET_KINDS = ['clock', 'weather', 'ai_usage', 'sessions', 'push_data', 'system_health', 'timer', 'news', 'sports_scores', 'photo', 'video', 'video_stream', 'plugin'];
const SIZE_MODES = ['contain', 'cover', 'stretch', 'actual'];
const ALIGN_VALUES = ['start', 'center', 'end'];
// Consumer names (U22): what the owner calls each widget. Deliberately not
// the server's WIDGET_SPECS labels for three renamed kinds - the Console and
// Workbench both render these, the spec labels stay server-side.
const WIDGET_LABELS = {
  clock: 'Time', weather: 'Weather', ai_usage: 'AI usage', sessions: 'Sessions', push_data: 'My data', system_health: 'System health', timer: 'Timer', news: 'News', sports_scores: 'Scores',
  photo: 'Photo', video: 'Video', video_stream: 'Live stream', plugin: 'Plugin',
};
// Fallback-capable kinds (U5): kinds a region may fall back to while its
// primary source degrades. Mirrors the server's FALLBACK_CAPABLE (computed
// from WIDGET_SPECS source ids plus clock); kept in step by hand because
// /widget-specs does not carry sourceId. test_widget_specs.py's parity test
// fails when the two drift.
const FALLBACK_CAPABLE = ['clock', 'weather', 'ai_usage', 'sessions', 'push_data', 'system_health', 'news', 'sports_scores'];
// S06 Add Widget browser: discovery groups, one-line purposes and the source
// each built-in kind reads. /widget-specs carries neither, so these are kept by
// hand like FALLBACK_CAPABLE; test_widget_specs.py's parity test fails when a
// kind is added to the server without an entry here. Groups are for finding a
// widget, not a schema. `sourceId` is the /sources id (push_data's completes
// with its dataset); a kind with no `sourceId` reads nothing from /sources.
const BROWSER_GROUPS = ['Information', 'Agents', 'System', 'Media', 'Extensions'];
const WIDGET_INFO = {
  clock: { group: 'Information', purpose: 'Large clock and date.', needs: 'Nothing; uses this Mac\'s clock' },
  weather: { group: 'Information', purpose: 'Current conditions and the five-day forecast.', needs: 'Open-Meteo, online', sourceId: 'weather' },
  news: { group: 'Information', purpose: 'Headlines from Ars Technica and Electrek.', needs: 'Online news feeds', sourceId: 'news' },
  sports_scores: { group: 'Information', purpose: 'Scores for Phoenix Suns and Austin FC.', needs: 'ESPN, online', sourceId: 'sports_scores' },
  timer: { group: 'Information', purpose: 'Countdown or work and rest timer.', needs: 'Nothing; started from Studio' },
  ai_usage: { group: 'Agents', purpose: 'Usage rings for your AI plans.', needs: 'The usage source', sourceId: 'ai_usage' },
  sessions: { group: 'Agents', purpose: 'Agent sessions running on this Mac.', needs: 'Agent hooks', sourceId: 'sessions' },
  system_health: { group: 'System', purpose: 'CPU, memory, battery, disk and network.', needs: 'This Mac', sourceId: 'system' },
  push_data: { group: 'Extensions', purpose: 'Rows of values another program pushes to Studio.', needs: 'A program posting to /events', sourceId: 'push:' },
  photo: { group: 'Media', purpose: 'One of nine bundled sample photos.', needs: 'Ready to use' },
  video: { group: 'Media', purpose: 'Play a video file on the display.', needs: 'A video file you choose' },
  video_stream: { group: 'Media', purpose: 'A live video stream.', needs: 'A stream address' },
  plugin: { group: 'Extensions', purpose: 'A custom plugin widget.', needs: 'Plugin code' },
};

let scene = null;
// U23: the active layout's timer regions from the server's `timers` payload,
// { "<region>": { status, phase, round, seconds_left } }. The rail's
// Start/Pause/Reset buttons follow each timer's status.
let timers = {};
const variantQueryNames = { a: 'A', console: 'A', b: 'B', workbench: 'B' };
const requestedVariant = new URLSearchParams(location.search).get('variant')?.toLowerCase();
let variant = variantQueryNames[requestedVariant] || 'A';
// S01-preview: two frames. `liveSrc` is what the panel shows (and the playing
// video); `editorSrc` is the selected draft. The canvas shows the draft unless
// a video takeover plays, until S05 adopts Edit/Live modes. A server that
// sends no editor fields leaves `editorSeen` false and the canvas on Live.
let liveSrc = null;
let lastPreviewAt = null;
let wsClosed = false;
let editorSrc = null;
let editorError = null;
let editorSeen = false;
let video = { state: 'stopped' };
let device = { state: 'preview-only' };
let live = { active: false, target_fps: 15, measured_fps: 0 };
// Session names by source id, read from /sources so the interrupt strip can
// name the session rather than show `agent:<harness>:<id>`.
const interruptNames = {};
let interruptNamesPending = false;
let dirty = false;
let dragDropHandled = false;
// S05a: Edit/Live is a client-only view mode. Switching it renders a different
// frame on this page and sends nothing: no scene, draft, rule, override, timer
// or panel sender state changes.
let mode = 'edit';
// S05a: saved-composition thumbnails (S01B), keyed by slot and cached by
// revision, so the 1-second tick never refetches one and a draft edit (which
// never changes a revision) can never replace a saved thumbnail.
const sceneThumbs = {};
// U22 tune rail: the selected half is client-side state (never a server op).
// Clicking a half on the panel moves it; it stays sticky across renders and
// falls back to the first non-empty region when its widget is gone.
let selectedRegion = null;
// U22 popover state: the settings gear popover, the Advanced pocket it opens,
// and the widget card whose placement popover is open (its kind, or null).
let settingsOpen = false;
// S05b: at a narrow desktop width the inspector is a drawer. Client-only view
// state like `mode`; it never reaches the server.
let inspectorOpen = false;
let advancedOpen = false;
// S07: the active space (Studio or Behavior) and the Why drawer. Client-only view state.
let activeSpace = 'studio';
let whyDrawerOpen = false;
let focusRule = null;
let placingWidget = null;
// S06: the Add Widget browser lives in the inspector column (the canvas stays
// visible so a drag can reach it). `browserTarget` is a region index when the
// browser was opened from Replace, otherwise null (a new placement).
// `inspectorScope` is client-only like `mode`: 'scene' shows the scene card
// with nothing selected, 'region' the selected region. Neither reaches the server.
let browserOpen = false;
let browserQuery = '';
let browserTarget = null;
let drawerBeforeBrowser = false;
let inspectorScope = 'region';
// /sources snapshots for the inspector's source row; read-only, refetched at
// most every SOURCES_REFRESH_MS when a source-bound region is selected.
let sourceSnapshots = null;
let sourceSettings = null;
let sourceSettingsPending = false;
let sourceSettingsFailed = false;
let sourceSetupNotice = '';
let weatherMatches = [];
let weatherSearchPending = false;
let weatherSearchNotice = '';
let sourceDrafts = { weatherQuery: '', weatherPlace: '', weatherLocation: '', sportsEnabled: false, sportsTeams: [], sportsForm: { label: '', sport: '', league: '', team_id: '', abbr: '' }, usageEnabled: false, usageProviders: ['codex', 'claude'], retainExecutable: false };
let sourceDraftsInitialized = false;
let sourceDraftsDirty = { weather: false, sports: false, usage: false };
let sourcesFailed = false;
let sourcesPending = false;
let sourcesAt = 0;
let sourcesNow = null;
const SOURCES_REFRESH_MS = 5000;
// S11: Preview state. Client-local simulated examples of the selected widget,
// drawn by the server's real renderer from checked-in fixtures. Never part of
// the scene, never broadcast, never on the tick, never sent to the panel.
let previewStates = null;
let previewStatesFailed = false;
let previewStatesPending = false;
const PREVIEW_REFRESH_MS = 500;
const preview = { base: '', fingerprint: '', state: null, phase: 'idle', result: null, error: '', seq: 0, timer: null };
// The picker's current staging record: { media_id, filename }. Never a path.
let staged = null;
let videoDecoder = { ready: null, message: 'Check FFmpeg before selecting a clip.' };
let videoDecoderCheckPending = false;
let videoSelectionPending = false;
let videoRequestController = null;
// Scene-slot storage state, mirrored from the server: { active, selected,
// saved[4], shapes[4], thumbnails[4] }. `active` is the persisted fallback
// slot; `selected` is the editor slot (S01-state). "slot" alone already means
// region position in this codebase, so every scene-slot name keeps the full
// term.
let sceneSlots = { active: 1, selected: 1, saved: [false, false, false, false], shapes: [null, null, null, null], thumbnails: [] };
// A switch requested while the selected slot had an unsaved draft, awaiting
// the save-or-discard-or-stay choice. The slot number is kept, not applied.
let pendingSceneSlot = null;
// What decides the glass right now, mirrored from the server's `display`
// payload: { tier, slot, override, interrupt, toast }. `override` true means
// the owner's slot pin is active (U9 manual override) and the rail shows the
// pinned strip; `interrupt`/`toast` drive U13's interrupt strip. The default
// object keeps pre-first-message reads defined.
let displayInfo = { tier: null, slot: null, override: false };
// Per-widget settings schemas from /widget-specs, keyed by widget kind. null
// until it arrives; specsFailed keeps a failed load visible as "Settings
// unavailable" instead of silently empty.
let widgetSpecs = null;
let samplePhotos = [];
let editorPreviewRevision = null;
let editorPreviewShape = null;
let editorPreviewPending = false;
let specsFailed = false;
// Rejected or locally invalid setting commits: "region:key" ->
// { region, key, message, sentValue }. sentValue is null for a local error
// that was never sent (empty number box); those clear on edit only.
const settingErrors = new Map();
// setWidgetSetting commits awaiting acknowledgement, oldest first. The
// broadcast never names the op that produced it, so an error message is
// attributed to the oldest commit the scene has not confirmed yet.
const pendingSettingOps = [];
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
let normalMoreOpen = false;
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
  { kind: 'system_health', label: 'System health', hint: 'Machine status' },
  { kind: 'photo', label: 'Sample photos', hint: 'Bundled collection' },
];
const MAX_FPS_LABEL = 30;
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
  const paused = wsClosed || !normalReconciled;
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
  if (wsClosed || !normalReconciled) {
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

connectWs();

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

// Studio loads the settings schemas once per page; until they arrive, or if
// loading fails, the rest of the Console works and the settings area says so.
fetch('/widget-specs').then(response => {
  if (!response.ok) throw new Error(`status ${response.status}`);
  return response.json();
}).then(payload => {
  widgetSpecs = {};
  samplePhotos = payload.photos || [];
  payload.widgets.forEach(w => { widgetSpecs[w.kind] = w; });
  render();
}).catch(() => {
  specsFailed = true;
  render();
});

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
  const rows = automationRules.rules.map(rule =>
    `<div class="automation-rule">if ${escapeHTML(rule.if.source)} is ${escapeHTML(rule.if.state)} &rarr; slot ${rule.show}</div>`
  ).join('');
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

function ruleText(rule) {
  const cond = rule.if || {};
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

function selectHTML(id, options, selected) {
  return `<select id="${id}">${options.map(o => `<option value="${o}" ${o === selected ? 'selected' : ''}>${o}</option>`).join('')}</select>`;
}

function regionFieldsHTML(i) {
  const r = scene.regions[i];
  if (!r) return '<div class="field empty-region-field">Empty slot</div>';
  const photoField = r.widget === 'photo'
    ? `<div class="field"><label>Photo index</label>${selectHTML(`photoindex-${i}`, [0, 1, 2, 3, 4, 5, 6, 7, 8], r.photoIndex)}</div>`
    : '';
  // Fit only has a visible effect on photos, so the select is photo-only here
  // too; the Console exposes it as the segmented control below.
  const sizeField = r.widget === 'photo'
    ? `<div class="field"><label>Size mode</label>${selectHTML(`sizemode-${i}`, SIZE_MODES, r.sizeMode)}</div>`
    : '';
  return `
    <div class="field"><label>Widget</label>${selectHTML(`widget-${i}`, allKinds(), r.widget)}</div>
    ${sizeField}
    <div class="field"><label>Align H</label>${selectHTML(`alignh-${i}`, ALIGN_VALUES, r.alignH)}</div>
    <div class="field"><label>Align V</label>${selectHTML(`alignv-${i}`, ALIGN_VALUES, r.alignV)}</div>
    ${photoField}
  `;
}

function fitControlHTML(i, r) {
  const labels = { contain: 'Contain', cover: 'Cover', stretch: 'Stretch', actual: 'Actual pixels' };
  return `<div class="field"><label>Fit</label><div class="seg fit-seg">
    ${SIZE_MODES.map(mode => `<button type="button" data-fit="${mode}" data-region="${i}" aria-pressed="${r.sizeMode === mode}">${labels[mode]}</button>`).join('')}
  </div></div>`;
}

function alignPadHTML(i, r) {
  const vWords = { start: 'top', center: 'center', end: 'bottom' };
  const hWords = { start: 'left', center: 'center', end: 'right' };
  // The restyled clock is inset:0 and self-centered inside its region, so
  // alignH/alignV cannot move it: show the photo-stretch note, not a dead pad.
  if (r.widget === 'clock') {
    return `<div class="field"><label>Alignment</label><div class="align-note">The clock fills its region, so alignment has no effect.</div></div>`;
  }
  const stretchPins = r.widget === 'photo' && r.sizeMode === 'stretch';
  const disabled = stretchPins ? 'disabled' : '';
  const cells = ALIGN_VALUES.map(v => ALIGN_VALUES.map(h =>
    `<button type="button" ${disabled} data-region="${i}" data-align-h="${h}" data-align-v="${v}" aria-label="Align ${vWords[v]} ${hWords[h]}" aria-pressed="${r.alignH === h && r.alignV === v}"></button>`
  ).join('')).join('');
  const note = stretchPins ? '<div class="align-note">Stretch fills the region, so alignment has no effect.</div>' : '';
  return `<div class="field"><label>Alignment</label><div class="align-pad">${cells}</div>${note}</div>`;
}

function settingsSpecFor(i) {
  if (!widgetSpecs || !scene || !scene.regions[i]) return null;
  return widgetSpecs[scene.regions[i].widget] || null;
}

function settingControlHTML(i, f, value) {
  const id = `setting-${i}-${f.key}`;
  const region = scene?.regions[i];
  const staticWeather = region?.widget === 'weather' && f.key === 'animation'
    && (region.settings?.template || 'Default') !== 'Default';
  const inactiveScenery = region?.widget === 'weather' && f.key === 'scenery'
    && !['Austin skyline', 'Austin Capitol'].includes(region.settings?.template);
  const attrs = `id="${escapeHTML(id)}" data-setting-region="${i}" data-setting-key="${escapeHTML(f.key)}"${staticWeather || inactiveScenery ? ` disabled aria-describedby="${id}-hint"` : ''}`;
  if (f.type === 'text') {
    return `<input ${attrs} type="text" maxlength="${f.maxLength}" value="${escapeHTML(value)}">`;
  }
  if (f.type === 'number') {
    const min = (f.minimum === null || f.minimum === undefined) ? '' : ` min="${f.minimum}"`;
    const max = (f.maximum === null || f.maximum === undefined) ? '' : ` max="${f.maximum}"`;
    return `<input ${attrs} type="number" step="any"${min}${max} value="${escapeHTML(value)}">`;
  }
  if (f.type === 'choice') {
    const options = f.choices.map(c =>
      `<option value="${escapeHTML(c)}"${c === value ? ' selected' : ''}>${escapeHTML(c)}</option>`).join('');
    return `<select ${attrs}>${options}</select>`;
  }
  if (f.type === 'boolean') {
    return `<input ${attrs} type="checkbox"${value ? ' checked' : ''}>`;
  }
  return '';
}

function settingsFormHTML(i) {
  if (specsFailed) {
    return `<div class="settings-form" data-settings-region="${i}"><div class="settings-unavailable">Settings unavailable</div></div>`;
  }
  const spec = settingsSpecFor(i);
  if (!spec || !spec.settings.length) return '';
  const r = scene.regions[i];
  const fields = spec.settings.map(f => {
    const has = Object.prototype.hasOwnProperty.call(r.settings || {}, f.key);
    const value = has ? r.settings[f.key] : f.default;
    const err = settingErrors.get(`${i}:${f.key}`);
    return `<div class="field setting-field">
      <label for="${escapeHTML(`setting-${i}-${f.key}`)}">${escapeHTML(f.label)}</label>
      ${settingControlHTML(i, f, value)}
      ${r.widget === 'weather' && f.key === 'animation' && (r.settings?.template || 'Default') !== 'Default'
        ? `<small id="setting-${i}-animation-hint">This template has no animation.</small>` : ''}
      ${r.widget === 'weather' && f.key === 'scenery'
        ? `<small id="setting-${i}-scenery-hint">${['Austin skyline', 'Austin Capitol'].includes(r.settings?.template)
          ? 'Scenery only; readings stay live. Night shading is automatic. Austin imagery does not change the weather location.'
          : 'Available with Austin skyline and Austin Capitol.'}</small>` : ''}
      <div class="setting-error" data-setting-error-region="${i}" data-setting-error-key="${escapeHTML(f.key)}"${err ? '' : ' hidden'}>${err ? escapeHTML(err.message) : ''}</div>
    </div>`;
  }).join('');
  return `<div class="settings-form" data-settings-region="${i}">${fields}</div>`;
}

function fallbackFieldHTML(i, r) {
  // A kind with no source_id and no capable-set membership (photo, video,
  // video_stream, plugin) can never degrade, so its select is disabled.
  // U22: consumer label and option names ("If unavailable, show", friendly
  // widget labels, None) - the op still carries the raw kind.
  const enabled = FALLBACK_CAPABLE.includes(r.widget);
  const options = [`<option value=""${r.fallback ? '' : ' selected'}>None</option>`]
    .concat(FALLBACK_CAPABLE.map(kind =>
      `<option value="${kind}"${r.fallback === kind ? ' selected' : ''}>${escapeHTML(labelFor(kind))}</option>`))
    .join('');
  return `<div class="field"><label>If unavailable, show</label><select id="fallback-${i}"${enabled ? '' : ' disabled'}>${options}</select></div>`;
}

// The tune rail's card for one region: the fields the U22 contract orders -
// schema form, position pad, fallback, then the kind-specific fields, then
// Remove. `data-region-controls` is the selector the existing gates share.
function regionControlsHTML(i) {
  const r = scene.regions[i];
  if (!r) return '';
  const isPhoto = r.widget === 'photo';
  const isMedia = r.widget === 'video' || r.widget === 'video_stream';
  return `<section class="region-controls" data-region-controls="${i}">
    ${settingsFormHTML(i)}
    ${alignPadHTML(i, r)}
    ${fallbackFieldHTML(i, r)}
    ${isPhoto ? fitControlHTML(i, r) : ''}
    ${isPhoto ? `<div class="field"><label>Which photo</label>${selectHTML(`photoindex-${i}`, [0, 1, 2, 3, 4, 5, 6, 7, 8], r.photoIndex)}</div>` : ''}
    ${isMedia ? videoFieldsHTML() : ''}
    ${r.widget === 'timer' ? timerFieldsHTML(i) : ''}
    <div class="field"><button type="button" class="remove-widget" data-remove-region="${i}">Remove</button></div>
  </section>`;
}

function splitFieldHTML() {
  return `
    <div class="field"><label>Layout</label><div class="fixed-layout">Horizontal split · 50/50</div></div>
  `;
}

// Template widgets (U18): folder-defined kinds the server registered at
// startup arrive in /widget-specs flagged `template`. They follow the
// built-in WIDGET_KINDS in the strip and carry their manifest label.
function templateKinds() {
  return widgetSpecs ? Object.values(widgetSpecs).filter(w => w.template).map(w => w.kind) : [];
}

function allKinds() {
  return WIDGET_KINDS.concat(templateKinds());
}

function labelFor(kind) {
  return WIDGET_LABELS[kind] || (widgetSpecs && widgetSpecs[kind] && widgetSpecs[kind].label) || kind;
}

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

// Save is the only way an edit reaches the panel (S01-preview), so its state
// must follow `dirty` even while typing keeps the form from rebuilding. The
// rail's Draft badge, the Show label and the Edit note follow it too.
function patchDraftButtons() {
  for (const id of ['saveScene', 'discardScene']) {
    const button = document.getElementById(id);
    if (button) button.disabled = !dirty;
  }
  const status = document.querySelector('.draft-status');
  if (status) {
    status.classList.toggle('dirty', dirty);
    status.textContent = dirty ? 'Unsaved' : 'Saved';
  }
  patchSceneRail();
  patchModeNote();
}

function normalPreviewShape() {
  return scene && JSON.stringify([selectedSlot(), scene.layout, scene.split.percent,
    scene.regions.map(region => region?.widget)]);
}

function patchPreview() {
  const preview = document.getElementById('preview');
  if (!preview) return;
  if (!debugMode) {
    const current = editorPreviewRevision === normalRevision;
    const sameRegions = editorPreviewShape === normalPreviewShape();
    const src = scene?.layout === 'empty' ? null : current || sameRegions ? editorSrc
      : !editorSeen && selectedSlot() === displayedSlot() ? liveSrc : null;
    preview.hidden = !src;
    if (src && preview.src !== src) preview.src = src;
    const notice = document.getElementById('ocPreviewStatus');
    if (notice) {
      notice.hidden = !!src || scene?.layout === 'empty';
      notice.textContent = current && editorError && !editorPreviewPending ? 'Preview unavailable' : 'Updating preview…';
    }
    return;
  }
  // Edit shows the selected draft; Live shows the actual runtime frame (the
  // video takeover included). A server without the editor channel leaves
  // `editorSeen` false, so Edit falls back to the Live frame.
  const useEditor = mode === 'edit' && editorSeen;
  const src = useEditor ? editorSrc : liveSrc;
  if (src) {
    preview.hidden = false;
    if (preview.src !== src) preview.src = src;
  } else if (useEditor) {
    preview.hidden = true;
  }
  let notice = document.getElementById('editor-preview-error');
  if (useEditor && editorError) {
    if (!notice) {
      notice = document.createElement('div');
      notice.id = 'editor-preview-error';
      notice.className = 'editor-preview-error';
      notice.setAttribute('role', 'alert');
      notice.setAttribute('data-editor-error', '');
      notice.style.cssText = 'position:absolute;left:8px;right:8px;bottom:8px;padding:6px 10px;border-radius:4px;background:#5c1a1a;color:#fff;font-size:12px;z-index:5';
      preview.insertAdjacentElement('afterend', notice);
    }
    // The server marks a slow first draw as pending; the editor broadcast
    // replaces it. Anything else is a real failure.
    notice.textContent = editorError === 'editor preview is still drawing'
      ? 'Editor preview is still drawing'
      : `Editor preview failed: ${editorError}`;
  } else if (notice) {
    notice.remove();
  }
}

function focusedSettingControl() {
  const el = document.activeElement;
  if (el && el.id === 'widgetSearch') return el;
  return el && el.closest && el.closest('.settings-form') ? el : null;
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

function sceneSetting(region, key) {
  const r = scene && scene.regions[region];
  return r && r.settings && Object.prototype.hasOwnProperty.call(r.settings, key)
    ? r.settings[key]
    : undefined;
}

// A scene whose stored value equals a commit's sent value acknowledges that
// commit: drop it from the pending queue and clear a satisfied inline error.
// The broadcast never names the op that produced it, so this value match is
// the acknowledgement.
function reconcileSettingCommits() {
  for (let i = pendingSettingOps.length - 1; i >= 0; i--) {
    const c = pendingSettingOps[i];
    if (sceneSetting(c.region, c.key) === c.value) pendingSettingOps.splice(i, 1);
  }
  for (const entry of Array.from(settingErrors.values())) {
    if (entry.sentValue === null) continue;
    if (sceneSetting(entry.region, entry.key) === entry.sentValue) {
      clearSettingError(entry.region, entry.key);
    }
  }
}

function settingErrorDiv(region, key) {
  return document.querySelector(
    `.setting-error[data-setting-error-region="${region}"][data-setting-error-key="${key}"]`
  );
}

function setSettingError(region, key, message, sentValue) {
  settingErrors.set(`${region}:${key}`, { region, key, message, sentValue });
  const div = settingErrorDiv(region, key);
  if (div) {
    div.hidden = false;
    div.textContent = message;
  }
}

function clearSettingError(region, key) {
  if (!settingErrors.delete(`${region}:${key}`)) return;
  const div = settingErrorDiv(region, key);
  if (div) {
    div.hidden = true;
    div.textContent = '';
  }
}

function commitSetting(el, region, key) {
  const spec = settingsSpecFor(region);
  const field = spec && spec.settings.find(f => f.key === key);
  if (!field) return;
  let value;
  if (field.type === 'boolean') {
    value = el.checked;
  } else if (field.type === 'number') {
    const raw = el.value.trim();
    const parsed = Number(raw);
    if (raw === '' || Number.isNaN(parsed)) {
      // Local rejection: an empty or non-numeric box sends nothing.
      setSettingError(region, key, 'Enter a number', null);
      return;
    }
    value = parsed;
  } else {
    value = el.value;
  }
  pendingSettingOps.push({ region, key, value });
  sendOp({ type: 'setWidgetSetting', region, key, value });
}

function widgetPreviewHTML(widget) {
  const preview = {
    clock: '<div class="thumb-clock">12:48</div>',
    weather: '<div class="thumb-weather"><b>72°</b><small>Partly cloudy</small></div>',
    ai_usage: '<div class="thumb-usage"><b>42%</b><small>AI usage</small><span></span></div>',
    photo: '<div class="thumb-photo"></div>',
    video: '<div class="thumb-video">▶</div>',
    video_stream: '<div class="thumb-stream"><b>LIVE</b><small>Video stream</small></div>',
    plugin: '<div class="thumb-plugin">✦<small>Plugin</small></div>',
  };
  return preview[widget] || `<div class="thumb-generic">${escapeHTML(labelFor(widget))}</div>`;
}

// --- S06: Add Widget browser ----------------------------------------------
// One catalog entry per registered kind (the built-ins plus the template
// kinds /widget-specs reports), searchable by name and purpose. Placement
// keeps the existing dropWidget op and its three targets; only the words
// change, so each choice says what it will do to the composition.

function widgetCatalog() {
  return allKinds().map(kind => {
    const info = WIDGET_INFO[kind];
    const spec = widgetSpecs && widgetSpecs[kind];
    if (info) return { kind, label: labelFor(kind), group: info.group, purpose: info.purpose, needs: info.needs };
    const origin = spec && spec.origin === 'local' ? 'your data folder' : 'the Studio repo';
    return { kind, label: labelFor(kind), group: 'Extensions', purpose: `Template widget from ${origin}.`, needs: 'Its own pushed data' };
  });
}

function browserMatches() {
  const terms = browserQuery.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return widgetCatalog().filter(w => {
    const haystack = `${w.label} ${w.kind} ${w.purpose} ${w.needs} ${w.group}`.toLowerCase();
    return terms.every(term => haystack.includes(term));
  });
}

// What one placement target does to the scene as it stands. Mirrors
// studio/ops.py's dropWidget: center always replaces the display; on a full
// display a side splits it (the existing widget moves to the other half); on
// a split a side replaces (or fills) that half. No top/bottom: the layout
// model has none.
function placementLabel(target) {
  const layout = scene.layout;
  if (target === 'center') return layout === 'empty' ? 'Full display' : 'Replace display';
  const side = target === 'left' ? 'left' : 'right';
  if (layout === 'empty') return `${side === 'left' ? 'Left' : 'Right'} half`;
  if (layout === 'full') return `Split ${side}`;
  const index = side === 'left' ? 0 : 1;
  return scene.regions[index] ? `Replace ${side} region` : `Fill ${side} region`;
}

function regionTarget(i) {
  return scene.layout === 'full' ? 'center' : (i === 0 ? 'left' : 'right');
}

function placementTargets() {
  if (browserTarget !== null && scene.regions[browserTarget]) return [regionTarget(browserTarget)];
  return ['center', 'left', 'right'];
}

function placementChoicesHTML() {
  if (!placingWidget) return '';
  const selected = selectedRegionIndex();
  const suggested = scene.layout === 'empty' || selected === null ? null : regionTarget(selected);
  const buttons = placementTargets().map(target =>
    `<button type="button" data-place="${target}"${target === suggested ? ' data-suggested="true"' : ''}>${placementLabel(target)}</button>`).join('');
  return `<div class="placement-popover" data-place-widget="${placingWidget}" role="group" aria-label="Place ${escapeHTML(labelFor(placingWidget))}">
    <div class="placement-title">Place ${escapeHTML(labelFor(placingWidget))}</div>
    <div class="placement-buttons">${buttons}</div>
  </div>`;
}

function browserCardHTML(w) {
  return `<div class="strip-cell">
    <button class="palette-card" type="button" draggable="true" data-widget="${w.kind}" aria-pressed="${placingWidget === w.kind}" aria-label="Add ${escapeHTML(w.label)} to the display">
      <span class="palette-preview" title="Illustration, not live data">${widgetPreviewHTML(w.kind)}</span>
      <span class="palette-name">${escapeHTML(w.label)}</span>
      <span class="palette-purpose">${escapeHTML(w.purpose)}</span>
      <span class="palette-needs">${escapeHTML(w.needs)}</span>
      <span class="palette-availability">Available</span>
    </button>
  </div>`;
}

function browserResultsHTML() {
  const matches = browserMatches();
  if (!matches.length) {
    return `<div class="browser-empty" role="status">No widget matches &ldquo;${escapeHTML(browserQuery.trim())}&rdquo;.</div>`;
  }
  return BROWSER_GROUPS.map(group => {
    const items = matches.filter(w => w.group === group);
    if (!items.length) return '';
    return `<section class="browser-group" data-group="${group}"><h3>${group}</h3><div class="browser-grid">${items.map(browserCardHTML).join('')}</div></section>`;
  }).join('');
}

function browserNoteHTML() {
  if (specsFailed) {
    return '<div class="browser-note" role="status">Widget details failed to load. Built-in widgets are listed; template widgets and settings are unavailable until Studio reloads.</div>';
  }
  if (!widgetSpecs) return '<div class="browser-note" role="status">Loading widget details&hellip;</div>';
  return '';
}

function browserIntroHTML() {
  if (browserTarget !== null && scene.regions[browserTarget]) {
    const half = scene.layout === 'full' ? 'the display' : (browserTarget === 0 ? 'the left region' : 'the right region');
    return `Replacing ${escapeHTML(labelFor(scene.regions[browserTarget].widget))} in ${half}`;
  }
  if (scene.layout === 'empty') return 'The display is empty';
  if (scene.layout === 'full') return `Display shows ${escapeHTML(labelFor(scene.regions[0].widget))}`;
  return 'Display is split in two';
}

function widgetBrowserHTML() {
  return `<div id="widgetBrowser" class="widget-browser" role="dialog" aria-label="Add widget">
    <div class="browser-head"><strong>Add widget</strong><button id="widgetBrowserClose" type="button">Close</button></div>
    <div class="browser-intro">${browserIntroHTML()}. Choose a widget, then where it goes; or drag a card onto the display.</div>
    <input id="widgetSearch" type="search" placeholder="Search widgets" aria-label="Search widgets" autocomplete="off" value="${escapeHTML(browserQuery)}">
    ${browserNoteHTML()}
    <div id="browserPlacement">${placementChoicesHTML()}</div>
    <div id="browserResults" class="browser-results">${browserResultsHTML()}</div>
  </div>`;
}

// The strip under the display is only the way in: no widget grid stays on
// screen, so the display keeps the room.
function addWidgetBarHTML() {
  return `<button id="addWidgetOpen" type="button" aria-expanded="${browserOpen ? 'true' : 'false'}" aria-controls="widgetBrowser">Add widget</button>
    <span class="strip-hint">${allKinds().length} widgets &middot; search by name or purpose</span>`;
}

function openBrowser(target = null) {
  if (!browserOpen) drawerBeforeBrowser = inspectorOpen;
  browserOpen = true;
  browserTarget = target;
  placingWidget = null;
  settingsOpen = false;
  render();
  setInspectorOpen(true);
  document.getElementById('widgetSearch')?.focus();
}

function closeBrowser() {
  if (!browserOpen) return;
  browserOpen = false;
  browserTarget = null;
  placingWidget = null;
  browserQuery = '';
  render();
  if (!drawerBeforeBrowser) setInspectorOpen(false);
  document.getElementById('addWidgetOpen')?.focus();
}

// Rebuild only the browser body, keeping the results scroll position, so a
// search keystroke or a card choice never rebuilds the shell.
function patchBrowser(focusSelector = null) {
  const results = document.getElementById('browserResults');
  const top = results ? results.scrollTop : 0;
  const el = document.getElementById('widgetBrowser');
  if (!el) return;
  el.outerHTML = widgetBrowserHTML();
  wireBrowser();
  const next = document.getElementById('browserResults');
  if (next) next.scrollTop = top;
  if (focusSelector) document.querySelector(focusSelector)?.focus();
}

function placeWidget(widget, target) {
  sendOp({ type: 'dropWidget', widget, target });
  finishPlacement(target);
}

// After any widget placement (choice or canvas drop): select what was placed,
// show its settings and put the browser away.
function finishPlacement(target) {
  selectedRegion = target === 'right' ? 1 : 0;
  inspectorScope = 'region';
  browserOpen = false;
  browserTarget = null;
  placingWidget = null;
  browserQuery = '';
  if (!drawerBeforeBrowser) setInspectorOpen(false);
  render();
}

function wireBrowser() {
  const search = document.getElementById('widgetSearch');
  if (search) {
    search.oninput = () => {
      browserQuery = search.value;
      const results = document.getElementById('browserResults');
      if (results) results.innerHTML = browserResultsHTML();
      wireBrowserCards();
    };
    search.onkeydown = event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();  // one Escape steps back once; the document handler must not also act
        if (placingWidget) {
          placingWidget = null;
          patchBrowser('#widgetSearch');
        } else if (browserQuery) {
          browserQuery = '';
          patchBrowser('#widgetSearch');
        } else {
          closeBrowser();
        }
      }
    };
  }
  const close = document.getElementById('widgetBrowserClose');
  if (close) close.onclick = closeBrowser;
  wireBrowserCards();
  wirePlacementChoices();
}

function wireBrowserCards() {
  document.querySelectorAll('#widgetBrowser .palette-card').forEach(card => {
    // Tap-to-place (U22): a click opens the placement choices for the card.
    // A real drag never fires click, so drag keeps its own path.
    card.onclick = () => {
      const widget = card.dataset.widget;
      placingWidget = placingWidget === widget ? null : widget;
      patchBrowser(placingWidget ? '.placement-popover button' : `.palette-card[data-widget="${CSS.escape(widget)}"]`);
    };
    card.ondragstart = event => {
      dragDropHandled = false;
      event.dataTransfer.setData('text/widget', card.dataset.widget);
      event.dataTransfer.effectAllowed = 'copy';
      document.getElementById('canvasInteraction')?.classList.add('dragging');
      // Deferred: changing the page under the drag source inside dragstart
      // can cancel the drag. is-dragging lets a narrow drawer step aside.
      setTimeout(() => document.querySelector('.console')?.classList.add('is-dragging'), 0);
    };
    card.ondragend = () => {
      document.getElementById('canvasInteraction')?.classList.remove('dragging');
      document.querySelector('.console')?.classList.remove('is-dragging');
    };
  });
}

function wirePlacementChoices() {
  document.querySelectorAll('#widgetBrowser .placement-popover [data-place]').forEach(button => {
    button.onclick = () => {
      const popover = button.closest('.placement-popover');
      placeWidget(popover.dataset.placeWidget, button.dataset.place);
    };
  });
}

function dropZoneHTML(target, label = '') {
  return `<div class="canvas-drop-zone target-${target}" data-drop-target="${target}" data-label="${placementLabel(target)}">${label}</div>`;
}

function selectedRegionIndex() {
  if (scene && scene.regions[selectedRegion]) return selectedRegion;
  if (!scene) return null;
  if (scene.regions[0]) return 0;
  if (scene.regions[1]) return 1;
  return null;
}

function canvasInteractionHTML() {
  // Live is a view of the panel, not an editor: no hit targets, no drop zones.
  if (mode === 'live') {
    return '<div id="canvasInteraction" class="canvas-interaction" hidden></div>';
  }
  const selected = selectedRegionIndex();
  if (scene.layout === 'empty') {
    return `<div id="canvasInteraction" class="canvas-interaction empty-interaction">${dropZoneHTML('center', 'Drop widget here')}</div>`;
  }
  if (scene.layout === 'full') {
    return `<div id="canvasInteraction" class="canvas-interaction">
      <div class="canvas-widget-hit full-hit ${selected === 0 ? 'selected' : ''}" draggable="true" data-slot="0" aria-label="Move ${escapeHTML(labelFor(scene.regions[0].widget))} widget"></div>
      ${dropZoneHTML('left')}${dropZoneHTML('center')}${dropZoneHTML('right')}
    </div>`;
  }
  const slots = [0, 1].map(i => scene.regions[i]
    ? `<div class="canvas-widget-hit slot-hit slot-${i} ${selected === i ? 'selected' : ''}" draggable="true" data-slot="${i}" aria-label="Move ${escapeHTML(labelFor(scene.regions[i].widget))} widget"></div>`
    : dropZoneHTML(i === 0 ? 'left' : 'right', 'Drop widget here')
  ).join('');
  return `<div id="canvasInteraction" class="canvas-interaction split-interaction">${slots}${dropZoneHTML('left')}${dropZoneHTML('center', 'Replace both')}${dropZoneHTML('right')}</div>`;
}

// U22 under-strip: what the canvas card carries below the preview - the
// Edit/Live view switch, which scene is being edited, the amber unsaved
// marker, Revert and Save. The buttons keep the saveScene / discardScene ops
// and ids the existing gates click.
function underStripHTML() {
  // S05b: the same controls and ids, moved above the display as the scene
  // header (title block left, Edit/Live and Save/Discard right).
  return `<div class="understrip">
    <div class="scene-title-block">
      <h2 class="scene-title">${sceneName(selectedSlot())}</h2>
      <div class="scene-meta"><span class="under-title">Desk panel &middot; ${sceneName(selectedSlot())}</span> <span class="draft-status ${dirty ? 'dirty' : ''}">${dirty ? 'Unsaved' : 'Saved'}</span></div>
    </div>
    <div class="under-actions">
      ${modeSwitchHTML()}
      <button id="inspectorToggle" type="button" aria-expanded="${inspectorOpen ? 'true' : 'false'}" aria-controls="inspectorRail">Inspector</button>
      <button id="discardScene" type="button" ${dirty ? '' : 'disabled'}>Revert</button>
      <button id="saveScene" type="button" ${dirty ? '' : 'disabled'}>Save</button>
    </div>
  </div>`;
}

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

// U22: the tune rail's media fields, consumer labels - no fps text, no
// resolution metadata. The Workbench keeps its own videoFieldHTML below,
// byte-identical to before (variant B does not change).
function videoFieldsHTML() {
  const active = video.state === 'playing' || video.state === 'starting';
  // Only the selected file's name is ever shown; its staged location stays server-side.
  const chosen = staged ? escapeHTML(staged.filename) : (video.filename ? escapeHTML(video.filename) : 'No file selected');
  const detail = video.message || (active ? video.state : 'Stopped');
  return `
    ${videoReadinessHTML()}
    <div class="field"><label>Video file</label><input id="videoFile" type="file" accept="video/*" ${active || videoSelectionPending || videoDecoder.ready !== true ? 'disabled' : ''}></div>
    <div class="field" id="videoChosen">${chosen}</div>
    ${videoSelectionPending ? '<div class="field"><button id="cancelVideoSelection" type="button">Cancel</button></div>' : ''}
    <div class="field video-buttons"><button id="startVideo" ${active || videoSelectionPending || !staged ? 'disabled' : ''}>Play</button><button id="stopVideo" ${active ? '' : 'disabled'}>Stop</button></div>
    <div class="field" id="videoStatus">${escapeHTML(detail)}</div>
  `;
}

function videoReadinessHTML() {
  const state = videoDecoder.ready === true ? 'ready' : videoDecoder.ready === false ? 'unavailable' : 'checking';
  const message = videoDecoderCheckPending ? 'Checking FFmpeg…' : videoDecoder.message;
  return `<div class="field" id="videoDecoderStatus" data-state="${state}" role="status">${escapeHTML(message)}</div>
    <div class="field"><button id="recheckVideoDecoder" type="button" ${videoDecoderCheckPending ? 'disabled' : ''}>${videoDecoder.ready === true ? 'Recheck FFmpeg' : 'Check FFmpeg'}</button></div>`;
}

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

// The tune rail (U22): one card for the selected half, plus a playback card
// when a clip is active or errored but the selected half is not a media
// region - Stop must stay reachable from anywhere.
function tuneRailHTML() {
  const i = selectedRegionIndex();
  const r = i !== null ? scene.regions[i] : null;
  const playbackCard = () => {
    const selectedIsMedia = r && (r.widget === 'video' || r.widget === 'video_stream');
    const playbackLive = video.state === 'playing' || video.state === 'starting' || video.state === 'error';
    return !selectedIsMedia && playbackLive
      ? `<div class="tune-card"><div class="tune-header"><span class="tune-widget">Playback</span></div>${videoFieldsHTML()}</div>`
      : '';
  };
  if (browserOpen) {
    return `<aside id="inspectorRail" class="tune-rail" aria-label="Inspector">${widgetBrowserHTML()}${playbackCard()}</aside>`;
  }
  const scope = r ? inspectorScope : 'scene';
  const tabs = r
    ? `<div class="seg inspector-scope" role="group" aria-label="Inspector context">
        <button type="button" data-scope="scene" aria-pressed="${scope === 'scene'}">Scene</button>
        <button type="button" data-scope="region" aria-pressed="${scope === 'region'}">Region</button>
      </div>`
    : '';
  let card;
  if (scope === 'region') {
    const side = scene.layout === 'full' ? 'Full screen' : (i === 0 ? 'Left half' : 'Right half');
    card = `<div class="tune-card" data-inspector-context="region">
      <div class="tune-header"><span class="tune-widget" title="${escapeHTML(labelFor(r.widget))}">${escapeHTML(labelFor(r.widget))}</span><span class="tune-side">${side}</span></div>
      <div class="tune-actions"><button type="button" data-replace-region="${i}">Replace&hellip;</button></div>
      ${sourceRowHTML(r)}
      <div id="previewState">${previewStateHTML()}</div>
      ${regionControlsHTML(i)}
    </div>`;
  } else {
    card = sceneCardHTML();
  }
  return `<aside id="inspectorRail" class="tune-rail" aria-label="Inspector"><div class="inspector-drawer-head"><strong>Inspector</strong><button id="inspectorClose" type="button">Close</button></div>${tabs}${card}${playbackCard()}<div class="tune-card alerts-card">${agentAlertsHTML()}</div></aside>`;
}

// Scene context: the facts about this scene, read-only. Save and Revert stay
// in the scene header; nothing here edits what a canvas or region control
// already edits.
function sceneCardHTML() {
  const layout = { empty: 'Empty display', full: 'One widget, full display', split: 'Two regions, left and right' }[scene.layout] || scene.layout;
  const parts = [0, 1].filter(n => scene.regions[n]).map(n => {
    const where = scene.layout === 'full' ? 'Display' : (n === 0 ? 'Left' : 'Right');
    return `<li>${where}: ${escapeHTML(labelFor(scene.regions[n].widget))}</li>`;
  }).join('');
  const truth = displayInfo && displayInfo.tier ? outputTruth() : null;
  const relation = truth && truth.scene
    ? (truth.scene === sceneName(selectedSlot()) ? `This scene is on the display (${truth.cause}).` : `The display shows ${truth.scene} (${truth.cause}); this scene is being edited.`)
    : 'Runtime relationship unknown.';
  const empty = scene.layout === 'empty'
    ? '<div class="tune-empty">Nothing is placed. Use Add widget under the display, or drag a widget onto it.</div>'
    : '<div class="tune-empty">Select a widget on the display to tune it here.</div>';
  return `<div class="tune-card" data-inspector-context="scene">
    <div class="tune-header"><span class="tune-widget">${sceneName(selectedSlot())}</span><span class="tune-side">${dirty ? 'Unsaved' : 'Saved'}</span></div>
    <dl class="scene-facts">
      <dt>Layout</dt><dd>${layout}</dd>
      <dt>Fallback</dt><dd>${sceneSlots.active ? `Persisted fallback: ${sceneName(sceneSlots.active)}` : 'No persisted fallback'}</dd>
      <dt>Runtime</dt><dd>${escapeHTML(relation)}</dd>
    </dl>
    ${parts ? `<ul class="scene-regions">${parts}</ul>` : ''}
    ${empty}
  </div>`;
}

// --- S06: source status for the selected region ---------------------------
// Read-only /sources snapshots, fetched when a source-bound region is shown
// and at most every SOURCES_REFRESH_MS. Selection alone sends no ops.
function sourceIdFor(r) {
  const info = WIDGET_INFO[r.widget];
  if (!info || !info.sourceId) return null;
  if (info.sourceId === 'push:') {
    const dataset = r.settings && r.settings.dataset;
    return dataset ? `push:${dataset}` : null;
  }
  return info.sourceId;
}

function sourceRowHTML(r) {
  const info = WIDGET_INFO[r.widget];
  if (!info) return '<div class="source-row" data-source-state="none"><span class="source-label">Source</span><span>Template data pushed by its program</span></div>';
  if (!info.sourceId) return `<div class="source-row" data-source-state="none"><span class="source-label">Source</span><span>${escapeHTML(info.needs)}</span></div>`;
  const id = sourceIdFor(r);
  let state;
  if (!id) state = 'No dataset chosen';
  else if (sourcesFailed) state = 'Status unavailable';
  else if (!sourceSnapshots) state = 'Checking status…';
  else {
    const snap = sourceSnapshots[id];
    state = !snap ? 'No data yet' : (snap.expired ? 'Stale' : ({ active: 'Active', idle: 'Idle', unavailable: 'Unavailable', error: 'Error' }[snap.state] || snap.state));
  }
  const link = id ? `<button type="button" class="source-link" data-goto-source="${escapeHTML(id)}">View source</button>` : '';
  return `<div class="source-row" data-source-state="${escapeHTML(state)}"><span class="source-label">Source</span><span>${escapeHTML(info.needs)}</span><span class="source-state">${escapeHTML(state)}</span>${link}</div>`;
}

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

function ensureSources() {
  if (browserOpen || sourcesPending) return;
  const i = selectedRegionIndex();
  const r = i !== null ? scene.regions[i] : null;
  if (!r || inspectorScope !== 'region' || !WIDGET_INFO[r.widget] || !WIDGET_INFO[r.widget].sourceId) return;
  if (Date.now() - sourcesAt < SOURCES_REFRESH_MS) return;
  loadSources();
}

let sourcesSeq = 0;
function loadSources() {
  const seq = ++sourcesSeq;
  sourcesPending = true;
  sourcesAt = Date.now();
  fetch('/sources').then(response => {
    if (!response.ok) throw new Error(`status ${response.status}`);
    return response.json();
  }).then(payload => {
    if (seq !== sourcesSeq) return;
    sourceSnapshots = payload.sources || {};
    sourcesNow = typeof payload.now === 'number' ? payload.now : null;
    sourcesFailed = false;
  }).catch(() => {
    if (seq === sourcesSeq) sourcesFailed = true;
  }).finally(() => {
    if (seq !== sourcesSeq) return;
    sourcesPending = false;
    if (focusedSettingControl() || browserOpen) return;
    if (activeSpace === 'sources') renderSourcesKeepingFocus(); else render();
  });
}

// S08: the Sources space refreshes on the same cadence as the inspector row.
function ensureSourcesSpace() {
  if (activeSpace !== 'sources' || sourcesPending) return;
  loadSourceSettings();
  if (Date.now() - sourcesAt < SOURCES_REFRESH_MS) return;
  loadSources();
}

setInterval(ensureSourcesSpace, 2000);

function loadSourceSettings() {
  if (sourceSettingsPending || (sourceSettings && Date.now() - sourceSettingsAt < SOURCES_REFRESH_MS)) return;
  const seq = ++sourceSettingsSeq;
  sourceSettingsPending = true;
  sourceSettingsAt = Date.now();
  fetch('/source-settings').then(response => {
    if (!response.ok) throw new Error('settings unavailable');
    return response.json();
  }).then(payload => {
    if (seq !== sourceSettingsSeq) return;
    sourceSettings = payload;
    sourceSettingsFailed = false;
  }).catch(() => {
    if (seq === sourceSettingsSeq) sourceSettingsFailed = true;
  }).finally(() => {
    if (seq !== sourceSettingsSeq) return;
    sourceSettingsPending = false;
    if (activeSpace === 'sources') renderSourcesKeepingFocus();
  });
}

let sourceSettingsSeq = 0;
let sourceSettingsAt = 0;

// --- S08: the Sources space ------------------------------------------------
// Read-only. Every field comes from /sources (state, updated_at, last_kind,
// error, expired, and the payload's key names); consumers come from the draft
// scene and from /why's displayed regions. /sources reports no provider and
// no refresh schedule, so neither is shown. Saved scenes other than the
// selected one expose only their layout, so their widgets are not listed.
const SOURCE_STATE_LABELS = { active: 'Active', idle: 'Idle', unavailable: 'Unavailable', error: 'Error', stale: 'Stale', missing: 'No data yet' };
const openSourceDetails = new Set();
let focusSourceId = null;

function sourceCardState(snapshot) {
  if (!snapshot) return 'missing';
  return snapshot.expired ? 'stale' : snapshot.state;
}

function sourceAgeText(updatedAt) {
  if (updatedAt === null || updatedAt === undefined) return 'No update recorded';
  if (sourcesNow === null) return 'Updated at an unknown time';
  const seconds = Math.max(0, Math.round(sourcesNow - updatedAt));
  if (seconds < 60) return `Updated ${seconds} s ago`;
  if (seconds < 3600) return `Updated ${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `Updated ${Math.round(seconds / 3600)} h ago`;
  return `Updated ${Math.round(seconds / 86400)} d ago`;
}

// { scope, region (1-based), widget, source|null } for every source-bound
// region the draft scene and the displayed scene hold. Template widgets have
// no WIDGET_INFO entry; they bind `push:<dataset>` like push_data does.
function sourceConsumers() {
  const list = [];
  if (scene) {
    scene.regions.forEach((r, i) => {
      if (!r) return;
      const info = WIDGET_INFO[r.widget];
      if (info && !info.sourceId) return;
      const dataset = r.settings && r.settings.dataset;
      list.push({ scope: 'Draft', region: i + 1, widget: r.widget, source: info ? sourceIdFor(r) : (dataset ? `push:${dataset}` : null) });
    });
  }
  if (whyData && !whyFailed && Array.isArray(whyData.regions)) {
    whyData.regions.forEach(r => {
      if (!r.widget || !r.source) return;
      list.push({ scope: 'On the display', region: r.index + 1, widget: r.widget, source: r.source });
    });
  }
  return list;
}

function sourceCardHTML(id, snapshot, consumers) {
  const key = sourceCardState(snapshot);
  const label = SOURCE_STATE_LABELS[key] || key;
  const updated = snapshot ? `<span class="source-updated">${escapeHTML(sourceAgeText(snapshot.updated_at))}</span>` : '';
  let reason = '';
  if (!snapshot) reason = '<p class="source-reason">Studio has not heard from this source yet, so there is no status to show.</p>';
  else if (snapshot.error) reason = `<p class="source-reason">${escapeHTML(snapshot.error)}</p>`;
  else if (key === 'stale') reason = '<p class="source-reason">This source has been silent longer than its allowed gap, so the display treats it as out of date.</p>';
  else if (key === 'unavailable') reason = '<p class="source-reason">The source reports it is unavailable.</p>';
  const kind = snapshot && snapshot.last_kind ? `<span class="source-kind">Last event: ${escapeHTML(snapshot.last_kind)}</span>` : '';
  const keys = snapshot && snapshot.data ? Object.keys(snapshot.data) : [];
  const fields = snapshot
    ? `<details data-source-details="${escapeHTML(id)}" ${openSourceDetails.has(id) ? 'open' : ''}><summary>Data fields</summary>
        <p class="source-fields">${keys.length ? `Fields: ${keys.map(escapeHTML).join(', ')}` : 'No data fields.'}</p>
        <p class="behavior-note">Values are not shown here.</p></details>`
    : '';
  const used = consumers.length
    ? `<ul class="source-consumers">${consumers.map(c => `<li>${c.scope} &middot; Region ${c.region} &middot; ${escapeHTML(labelFor(c.widget))}${id.startsWith('push:') ? ' (dataset chosen in the widget settings)' : ''}</li>`).join('')}</ul>`
    : '<p class="behavior-note">No widget in the draft or on the display reads this source.</p>';
  return `<li class="source-card" data-source-id="${escapeHTML(id)}" data-source-state="${escapeHTML(key)}" tabindex="-1">
    <div class="source-card-head"><h3>${escapeHTML(id)}</h3><span class="source-state-label">${escapeHTML(label)}</span></div>
    <div class="source-meta">${updated}${kind}</div>${reason}${used}${fields}</li>`;
}

function setupWeatherHTML() {
  const weather = sourceSettings && sourceSettings.weather ? sourceSettings.weather : {};
  const currentPlace = weather.configured ? weather.place : 'Not configured';
  const matches = weatherMatches.map((match, index) => `<button type="button" class="source-match" data-weather-match="${index}">${escapeHTML(match.place)} <span>${escapeHTML(match.location)}</span></button>`).join('');
  return `<section class="source-setup-card" aria-labelledby="weather-setup-title">
    <h2 id="weather-setup-title">Weather</h2><p class="behavior-note">${escapeHTML(currentPlace)}. Weather uses Open-Meteo and refreshes at most hourly.</p>
    <label for="weatherPlaceSearch">City or ZIP code</label><div class="source-form-row"><input id="weatherPlaceSearch" maxlength="80" autocomplete="off" value="${escapeHTML(sourceDrafts.weatherQuery)}"><button type="button" data-weather-search ${weatherSearchPending ? 'disabled' : ''}>${weatherSearchPending ? 'Searching…' : 'Find places'}</button></div>
    <p class="behavior-note">Search runs only when you select Find places. The text you enter is sent to Open-Meteo for this lookup. ${matches ? 'Choose the matching city below.' : escapeHTML(weatherSearchNotice)}</p>
    ${matches ? `<div class="source-match-list">${matches}</div>` : ''}
    <label for="weatherPlace">Display label</label><input id="weatherPlace" maxlength="80" value="${escapeHTML(sourceDrafts.weatherPlace)}">
    <label for="weatherLocation">Coordinates (latitude, longitude)</label><input id="weatherLocation" maxlength="48" placeholder="30.2672,-97.7431" value="${escapeHTML(sourceDrafts.weatherLocation)}">
    <p class="behavior-note">You can enter coordinates directly when lookup is unavailable.</p>
    <button type="button" data-save-source="weather">Save weather</button>
    <p class="behavior-note source-credit">Geocoding by <a href="https://open-meteo.com/en/docs/geocoding-api" target="_blank" rel="noopener">Open-Meteo</a>, using GeoNames under <a href="https://open-meteo.com/en/licence" target="_blank" rel="noopener">CC BY 4.0</a>. Review <a href="https://open-meteo.com/en/terms" target="_blank" rel="noopener">Open-Meteo terms</a>.</p>
  </section>`;
}

function setupSportsHTML() {
  const rows = sourceDrafts.sportsTeams.map((team, index) => `<li><span>${escapeHTML(team.label)} · ${escapeHTML(team.sport)}/${escapeHTML(team.league)} · ${escapeHTML(team.abbr)}</span><button type="button" data-remove-team="${index}" aria-label="Remove ${escapeHTML(team.label)}">Remove</button></li>`).join('');
  return `<section class="source-setup-card" aria-labelledby="sports-setup-title">
    <h2 id="sports-setup-title">Sports scores</h2><p class="behavior-note">Optional. Uses ESPN's public scoreboard identifiers. When off, Studio sends no sports requests.</p>
    <label class="source-check"><input id="sportsEnabled" type="checkbox" ${sourceDrafts.sportsEnabled ? 'checked' : ''}> Enable followed teams</label>
    <ul class="source-team-list">${rows || '<li>No teams added.</li>'}</ul>
    <div class="source-team-fields"><label for="teamLabel">Team name</label><input id="teamLabel" maxlength="80" placeholder="Austin FC" value="${escapeHTML(sourceDrafts.sportsForm.label)}">
      <label for="teamSport">Sport</label><input id="teamSport" maxlength="64" placeholder="soccer" value="${escapeHTML(sourceDrafts.sportsForm.sport)}">
      <label for="teamLeague">League</label><input id="teamLeague" maxlength="64" placeholder="usa.1" value="${escapeHTML(sourceDrafts.sportsForm.league)}">
      <label for="teamId">ESPN team ID</label><input id="teamId" maxlength="64" placeholder="20906" value="${escapeHTML(sourceDrafts.sportsForm.team_id)}">
      <label for="teamAbbr">Abbreviation</label><input id="teamAbbr" maxlength="64" placeholder="ATX" value="${escapeHTML(sourceDrafts.sportsForm.abbr)}">
      <button type="button" data-add-team>Add team</button></div>
    <button type="button" data-save-source="sports">Save sports</button>
  </section>`;
}

function setupUsageHTML() {
  const usage = sourceSettings && sourceSettings.usage ? sourceSettings.usage : {};
  const state = usage.incomplete ? 'Provider setup is incomplete.' : usage.enabled ? 'Configured.' : 'Off.';
  return `<section class="source-setup-card" aria-labelledby="usage-setup-title">
    <h2 id="usage-setup-title">AI usage</h2><p class="behavior-note">${state} Optional; uses your existing quota helper without refreshing credentials.</p>
    <label class="source-check"><input id="usageEnabled" type="checkbox" ${sourceDrafts.usageEnabled ? 'checked' : ''}> Enable usage</label>
    <fieldset><legend>Providers</legend><label class="source-check"><input type="checkbox" data-usage-provider="codex" ${sourceDrafts.usageProviders.includes('codex') ? 'checked' : ''}> Codex</label><label class="source-check"><input type="checkbox" data-usage-provider="claude" ${sourceDrafts.usageProviders.includes('claude') ? 'checked' : ''}> Claude</label></fieldset>
    <p class="behavior-note">The existing quota helper command stays in local source settings. Reflktive never sends the command path from this page.</p>
    <button type="button" data-save-source="usage">Save usage</button>
  </section>`;
}

function setupSourcesHTML() {
  if (sourceSettingsPending && !sourceSettings) return '<p class="behavior-note" role="status">Loading source setup…</p>';
  if (sourceSettingsFailed && !sourceSettings) return '<p class="behavior-note" role="status">Source setup could not be loaded. Retry by reopening Sources.</p>';
  if (!sourceSettings) return '';
  if (!sourceDraftsInitialized) {
    const weather = sourceSettings.weather || {};
    const sports = sourceSettings.sports || {};
    const usage = sourceSettings.usage || {};
    sourceDrafts.weatherPlace = weather.place || '';
    sourceDrafts.weatherLocation = weather.location || '';
    sourceDrafts.sportsEnabled = !!sports.enabled;
    sourceDrafts.sportsTeams = Array.isArray(sports.teams) ? sports.teams.slice() : [];
    sourceDrafts.usageEnabled = !!usage.enabled;
    sourceDrafts.usageProviders = usage.providers && usage.providers.length ? usage.providers.slice() : ['codex', 'claude'];
    sourceDrafts.retainExecutable = !!usage.custom_executable;
    sourceDraftsInitialized = true;
  }
  const notice = sourceSetupNotice ? `<p class="source-setup-notice" role="status">${escapeHTML(sourceSetupNotice)}</p>` : '';
  const paused = wsClosed || !normalReconciled;
  const pauseNote = paused ? '<p class="source-setup-notice" role="status">Source changes are paused until Studio reconnects and sends current state.</p>' : '';
  return `<section class="source-setup" aria-labelledby="source-setup-title"><h2 id="source-setup-title">Set up sources</h2>${pauseNote}${notice}${setupWeatherHTML()}${setupSportsHTML()}${setupUsageHTML()}</section>`;
}

function sourcesViewHTML() {
  let body;
  if (sourcesFailed && !sourceSnapshots) {
    body = '<p class="behavior-note" role="status">Source status could not be loaded, so nothing is known about the sources right now. It tries again every few seconds.</p>';
  } else if (!sourceSnapshots) {
    body = '<p class="behavior-note" role="status">Loading sources&hellip;</p>';
  } else {
    const consumers = sourceConsumers();
    const ids = Object.keys(sourceSnapshots);
    consumers.forEach(c => { if (c.source && !ids.includes(c.source)) ids.push(c.source); });
    const dynamic = consumers.filter(c => !c.source);
    const cards = ids.sort().map(id => sourceCardHTML(id, sourceSnapshots[id], consumers.filter(c => c.source === id))).join('');
    const unbound = dynamic.length
      ? `<section aria-labelledby="src-dynamic"><h2 id="src-dynamic">Not bound to a source</h2>
          <ul class="source-dynamic">${dynamic.map(c => `<li>${c.scope} &middot; Region ${c.region} &middot; ${escapeHTML(labelFor(c.widget))}: no dataset chosen, so it reads no source yet</li>`).join('')}</ul></section>`
      : '';
    const banner = sourcesFailed ? '<p class="behavior-note" role="status">Source status could not be refreshed. These cards show the last known data and may be out of date.</p>' : '';
    const whyNote = whyFailed ? '<p class="behavior-note">What the display reads could not be loaded, so only the draft is listed as a consumer.</p>' : '';
    body = `${banner}${whyNote}${ids.length ? `<ul class="source-list">${cards}</ul>` : '<p class="behavior-note">No sources have reported yet.</p>'}${unbound}
      <p class="behavior-note">Draft is the scene being edited; On the display lists the scene Studio has chosen to show. It does not confirm what is on the physical panel. Other saved scenes are not listed because the runtime reports only their layout.</p>
      <p class="behavior-note">Studio polls enabled sources itself. Save a source below to apply its validated settings and request one fresh poll.</p>${setupSourcesHTML()}`;
  }
  return `<main class="behavior-view sources-view" aria-label="Sources">
    <div class="behavior-inner" data-space-view="sources">
      <h1>Sources</h1>
      <p class="behavior-lede">What feeds the widgets, how fresh it is, and what is broken.</p>
      ${body}
    </div>
  </main>`;
}

function gotoSource(id) {
  whyDrawerOpen = false;
  inspectorOpen = false;
  focusSourceId = id;
  if (activeSpace !== 'sources') setSpace('sources'); else render();
  focusSourceCard();
}

function focusSourceCard() {
  if (focusSourceId === null) return;
  const target = Array.from(document.querySelectorAll('.source-card')).find(el => el.dataset.sourceId === focusSourceId);
  if (!target) return;
  focusSourceId = null;
  target.scrollIntoView({ block: 'center' });
  target.focus();
}

function renderSourcesKeepingFocus() {
  const active = document.activeElement;
  const card = active && active.closest ? active.closest('.source-card') : null;
  const keep = card ? card.dataset.sourceId : null;
  const summary = active && active.tagName === 'SUMMARY' && active.parentElement ? active.parentElement.dataset.sourceDetails : null;
  const focusId = active && active.id ? active.id : null;
  const selectionStart = active && typeof active.selectionStart === 'number' ? active.selectionStart : null;
  const selectionEnd = active && typeof active.selectionEnd === 'number' ? active.selectionEnd : null;
  const space = active && active.closest ? active.closest('[data-space-go]') : null;
  const spaceGo = space ? space.dataset.spaceGo : null;
  render();
  if (focusId && document.getElementById(focusId)) {
    const target = document.getElementById(focusId);
    target.focus();
    if (selectionStart !== null && typeof target.setSelectionRange === 'function') target.setSelectionRange(selectionStart, selectionEnd);
    return;
  }
  if (spaceGo) { document.querySelector(`[data-space-go="${spaceGo}"]`)?.focus(); return; }
  if (summary) { document.querySelector(`[data-source-details="${summary}"] summary`)?.focus(); return; }
  if (keep !== null) {
    focusSourceId = keep;
    focusSourceCard();
  }
}

function wireSources() {
  const mutationsPaused = wsClosed || !normalReconciled;
  document.querySelectorAll('.source-setup-card [data-weather-search], .source-setup-card [data-add-team], .source-setup-card [data-remove-team], .source-setup-card [data-save-source]').forEach(button => { button.disabled = mutationsPaused; });
  document.querySelectorAll('[data-goto-source]').forEach(button => {
    button.onclick = () => gotoSource(button.dataset.gotoSource);
  });
  document.querySelectorAll('[data-source-details]').forEach(details => {
    details.ontoggle = () => {
      if (details.open) openSourceDetails.add(details.dataset.sourceDetails);
      else openSourceDetails.delete(details.dataset.sourceDetails);
    };
  });
  const search = document.querySelector('[data-weather-search]');
  if (search) search.onclick = () => {
    if (wsClosed || !normalReconciled) return;
    const input = document.getElementById('weatherPlaceSearch');
    sourceDrafts.weatherQuery = input ? input.value : '';
    weatherSearchPending = true;
    weatherSearchNotice = '';
    renderSourcesKeepingFocus();
    fetch(`/source-settings/weather/search?q=${encodeURIComponent(sourceDrafts.weatherQuery)}`).then(async response => {
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || 'Place lookup failed. Enter coordinates instead.');
      weatherMatches = Array.isArray(payload.matches) ? payload.matches : [];
      weatherSearchNotice = weatherMatches.length ? '' : 'No matches found. Enter coordinates directly.';
    }).catch(error => { weatherMatches = []; weatherSearchNotice = error.message || 'Place lookup failed. Enter coordinates instead.'; }).finally(() => {
      weatherSearchPending = false;
      renderSourcesKeepingFocus();
    });
  };
  document.querySelectorAll('[data-weather-match]').forEach(button => {
    button.onclick = () => {
      const match = weatherMatches[Number(button.dataset.weatherMatch)];
      if (!match) return;
      sourceDrafts.weatherPlace = match.place;
      sourceDrafts.weatherLocation = match.location;
      sourceDraftsDirty.weather = true;
      weatherMatches = [];
      renderSourcesKeepingFocus();
    };
  });
  ['weatherPlaceSearch', 'weatherPlace', 'weatherLocation'].forEach(id => {
    const input = document.getElementById(id);
    if (!input) return;
    input.oninput = () => {
      sourceDraftsDirty.weather = true;
      if (id === 'weatherPlaceSearch') sourceDrafts.weatherQuery = input.value;
      if (id === 'weatherPlace') sourceDrafts.weatherPlace = input.value;
      if (id === 'weatherLocation') sourceDrafts.weatherLocation = input.value;
    };
  });
  const sportsEnabled = document.getElementById('sportsEnabled');
  if (sportsEnabled) sportsEnabled.onchange = () => { sourceDrafts.sportsEnabled = sportsEnabled.checked; sourceDraftsDirty.sports = true; };
  const addTeam = document.querySelector('[data-add-team]');
  ['teamLabel', 'teamSport', 'teamLeague', 'teamId', 'teamAbbr'].forEach((id, index) => {
    const input = document.getElementById(id);
    if (!input) return;
    const key = ['label', 'sport', 'league', 'team_id', 'abbr'][index];
    input.oninput = () => { sourceDrafts.sportsForm[key] = input.value; sourceDraftsDirty.sports = true; };
  });
  if (addTeam) addTeam.onclick = () => {
    if (wsClosed || !normalReconciled) return;
    const value = id => (document.getElementById(id)?.value || '').trim();
    const label = value('teamLabel'); const sport = value('teamSport'); const league = value('teamLeague'); const team_id = value('teamId'); const abbr = value('teamAbbr');
    if (!label || !sport || !league || !team_id || !abbr || sourceDrafts.sportsTeams.length >= 32) {
      sourceSetupNotice = 'Enter all five team fields. Up to 32 teams are supported.';
    } else {
      const keyBase = `${abbr}-${team_id}`.toLowerCase().replace(/[^a-z0-9_.-]/g, '-').slice(0, 64);
      sourceDrafts.sportsTeams.push({ key: keyBase, label, sport, league, team_id, abbr, goal_toasts: false, final_toasts: false });
      sourceDrafts.sportsForm = { label: '', sport: '', league: '', team_id: '', abbr: '' };
      sourceDraftsDirty.sports = true;
      sourceSetupNotice = '';
    }
    renderSourcesKeepingFocus();
  };
  document.querySelectorAll('[data-remove-team]').forEach(button => {
    button.onclick = () => { sourceDrafts.sportsTeams.splice(Number(button.dataset.removeTeam), 1); sourceDraftsDirty.sports = true; renderSourcesKeepingFocus(); };
  });
  document.querySelectorAll('[data-usage-provider]').forEach(input => {
    input.onchange = () => {
      const provider = input.dataset.usageProvider;
      sourceDrafts.usageProviders = input.checked ? [...new Set([...sourceDrafts.usageProviders, provider])] : sourceDrafts.usageProviders.filter(item => item !== provider);
      sourceDraftsDirty.usage = true;
    };
  });
  const usageEnabled = document.getElementById('usageEnabled');
  if (usageEnabled) usageEnabled.onchange = () => { sourceDrafts.usageEnabled = usageEnabled.checked; sourceDraftsDirty.usage = true; };
  document.querySelectorAll('[data-save-source]').forEach(button => {
    button.onclick = async () => {
      if (wsClosed || !normalReconciled) return;
      const section = button.dataset.saveSource;
      sourceSetupNotice = '';
      let value;
      if (section === 'weather') {
        sourceDrafts.weatherPlace = document.getElementById('weatherPlace')?.value.trim() || '';
        sourceDrafts.weatherLocation = document.getElementById('weatherLocation')?.value.trim() || '';
        value = { location: sourceDrafts.weatherLocation, place: sourceDrafts.weatherPlace };
      } else if (section === 'sports') {
        value = { enabled: sourceDrafts.sportsEnabled, teams: sourceDrafts.sportsTeams };
      } else {
        value = { enabled: sourceDrafts.usageEnabled, providers: sourceDrafts.usageProviders };
        if (sourceSettings?.usage?.custom_executable) value.retain_executable = true;
      }
      button.disabled = true;
      try {
        const response = await fetch(`/source-settings/${section}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.detail || 'Settings could not be saved.');
        sourceDraftsDirty[section] = false;
        sourceSetupNotice = 'Saved. A fresh poll was requested; source status will update when it completes.';
        sourceSettings = null;
        sourceSettingsAt = 0;
        sourceSettingsPending = false;
        sourceSettingsFailed = false;
        loadSourceSettings();
        sourcesAt = 0;
        loadSources();
      } catch (error) {
        sourceSetupNotice = error.message || 'Settings could not be saved.';
      } finally {
        button.disabled = false;
        renderSourcesKeepingFocus();
      }
    };
  });
  focusSourceCard();
}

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
  if (wsClosed) { previewState = 'error'; previewClaim = 'The connection to the runtime closed, so this page’s preview is frozen.'; }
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
  facts.push(systemFactHTML('connection', 'Runtime connection', wsClosed ? 'closed' : 'open',
    wsClosed ? 'Closed: this page is no longer receiving updates. Reload to reconnect.' : 'Connected: this page is receiving updates.'));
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

// The gear popover opens the Advanced pocket; alert switches live in the
// rail's Alerts card. Open state survives websocket rebuilds.
function settingsPopoverHTML() {
  return `<div class="settings-popover" ${settingsOpen ? '' : 'hidden'}>
    <button id="advancedOpen" type="button">Advanced&hellip;</button>
  </div>`;
}

function advancedPocketHTML() {
  return `<div class="advanced-pocket" ${advancedOpen ? '' : 'hidden'} role="dialog" aria-label="Advanced">
    <div class="pocket-head"><strong>Advanced</strong><button id="advancedClose" type="button">Close</button></div>
    ${whySectionHTML()}
    ${automationRulesHTML()}
  </div>`;
}

function openAdvanced() {
  advancedOpen = true;
  settingsOpen = false;
  if (whyData === null || whyStale) refreshWhy();
  fetchRulesOnce();
  render();
}

// Workbench-only video block (variant B is unchanged by U22, fps text kept).
function videoFieldHTML() {
  const active = video.state === 'playing' || video.state === 'starting';
  // Only the selected file's name is ever shown; its staged location stays server-side.
  const chosen = staged ? escapeHTML(staged.filename) : (video.filename ? escapeHTML(video.filename) : 'No file selected');
  const detail = video.message || (active ? `${video.state} at ${video.fps || MAX_FPS_LABEL} fps` : 'Stopped');
  return `
    <h2>Video</h2>
    ${videoReadinessHTML()}
    <div class="field"><label>Local video file</label><input id="videoFile" type="file" accept="video/*" ${active || videoSelectionPending || videoDecoder.ready !== true ? 'disabled' : ''}></div>
    <div class="field" id="videoChosen">${chosen}</div>
    ${videoSelectionPending ? '<div class="field"><button id="cancelVideoSelection" type="button">Cancel</button></div>' : ''}
    <div class="field"><button id="startVideo" ${active || videoSelectionPending || !staged ? 'disabled' : ''}>Play at 30 fps</button><button id="stopVideo" ${active ? '' : 'disabled'}>Stop video</button></div>
    <div class="field" id="videoStatus">${escapeHTML(detail)}</div>
  `;
}

// Workbench-only status chip (variant B is unchanged by U22).
function deviceStatusHTML() {
  const states = {
    'preview-only': { label: 'Preview only', color: '#8b96a5' },
    connecting: { label: 'Connecting to panel', color: '#d29922' },
    retrying: { label: device.message || 'Retrying panel connection', color: '#d29922' },
    connected: { label: 'Panel connected', color: '#3fb950' },
    error: { label: device.message || 'Panel error', color: '#f85149' },
  };
  const status = states[device.state] || { label: 'Panel status unknown', color: '#d29922' };
  return `<span class="dot" style="background:${status.color}"></span>${escapeHTML(status.label)}`;
}

function liveStatusText() {
  return live.active ? `Live ${live.measured_fps.toFixed(1)} / ${live.target_fps} fps` : '';
}

// U22 Console connection pill: consumer label and the F palette's dots.
function consoleDeviceStatusHTML() {
  const states = {
    'preview-only': { label: 'Preview only', color: '#86868b' },
    connecting: { label: 'Connecting to display', color: '#c97a00' },
    retrying: { label: device.message || 'Retrying display connection', color: '#c97a00' },
    connected: { label: 'Display connected', color: '#34c759' },
    error: { label: device.message || 'Panel error', color: '#ff3b30' },
  };
  const status = states[device.state] || { label: device.message || 'Panel status unknown', color: '#c97a00' };
  return `<span class="dot" style="background:${status.color}"></span>${escapeHTML(status.label)}`;
}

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

async function stageSelectedFile(file) {
  videoSelectionPending = true;
  videoRequestController = new AbortController();
  const controller = videoRequestController;
  video = { state: 'checking', message: 'Checking the clip and its first frame…' };
  render();
  const body = new FormData();
  body.append('file', file);
  try {
    const response = await fetch('/video-source', { method: 'POST', body, signal: controller.signal });
    if (videoRequestController !== controller) return;
    if (!response.ok) {
      const problem = await response.json().catch(() => ({}));
      staged = null;
      video = { ...video, state: 'error', message: problem.detail || `could not stage the file (${response.status})` };
    } else {
      staged = await response.json();
      video = { state: 'stopped' };
    }
  } catch (err) {
    if (videoRequestController !== controller || err?.name === 'AbortError') return;
    staged = null;
    video = { ...video, state: 'error', message: 'Could not check this clip. Check the connection and choose it again.' };
  } finally {
    if (videoRequestController === controller) {
      videoRequestController = null;
      videoSelectionPending = false;
      render();
    }
  }
}

async function refreshVideoDecoder() {
  if (videoDecoderCheckPending) return;
  videoDecoderCheckPending = true;
  render();
  try {
    const response = await fetch('/video-readiness', { cache: 'no-store' });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error('The decoder check could not reach Studio.');
    videoDecoder = { ready: result.ready === true, message: result.message || 'FFmpeg is unavailable. Check STUDIO_FFMPEG and recheck.' };
  } catch (_) {
    videoDecoder = { ready: false, message: 'Could not check FFmpeg. Check the Studio connection and recheck.' };
  } finally {
    videoDecoderCheckPending = false;
    render();
  }
}

async function cancelVideoSelection() {
  const controller = videoRequestController;
  videoRequestController = null;
  videoSelectionPending = true;
  staged = null;
  video = { state: 'checking', message: 'Cancelling the clip check…' };
  if (controller) controller.abort();
  render();
  await fetch('/video-cancel', { method: 'POST' }).catch(() => {});
  videoSelectionPending = false;
  video = { state: 'stopped' };
  render();
}

// S05b: the four spaces. Only Studio exists; the others are planned and are
// plain text, not controls, so nothing here can look like a working link.
function spaceNavHTML() {
  const icon = {
    studio: '<rect x="3" y="5" width="18" height="13" rx="2"/><path d="M7 21h10M12 18v3"/>',
    behavior: '<path d="M4 7h16M4 12h16M4 17h16"/>',
    sources: '<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6"/>',
    system: '<rect x="4" y="4" width="16" height="12" rx="2"/><path d="M8 20h8"/>',
  };
  const svg = key => `<svg viewBox="0 0 24 24" aria-hidden="true">${icon[key]}</svg>`;
  const live = (key, label) =>
    `<li class="space${activeSpace === key ? ' active' : ''}" data-space="${key}"${activeSpace === key ? ' aria-current="page"' : ''}><button type="button" class="space-btn" data-space-go="${key}">${svg(key)}<span class="space-name">${label}</span></button></li>`;
  const planned = (key, label) =>
    `<li class="space planned" data-space="${key}" aria-disabled="true">${svg(key)}<span class="space-name">${label}</span><span class="space-state">Planned</span></li>`;
  return `<nav class="space-nav" aria-label="Main spaces"><ul>
    ${live('studio', 'Studio')}${live('behavior', 'Automation')}${live('sources', 'Sources')}${live('system', 'System')}
  </ul></nav>`;
}

const inspectorNarrow = window.matchMedia('(max-width: 1180px)');

function inspectorDrawer() {
  if (variant !== 'A' || activeSpace !== 'studio' || !inspectorOpen || !inspectorNarrow.matches
      || whyDrawerOpen || advancedOpen || settingsOpen || document.getElementById('debugExitDialog')) return null;
  return document.getElementById('inspectorRail');
}

function inspectorTabStops(rail) {
  return Array.from(rail.querySelectorAll('button, input, select, textarea, a[href], [tabindex]'))
    .filter(el => !el.disabled && el.tabIndex >= 0 && el.getClientRects().length
      && getComputedStyle(el).visibility !== 'hidden');
}

// The same rail is a normal desktop column and a keyboard-contained narrow
// drawer. Re-derive after shell rebuilds and breakpoint changes, not just clicks.
function syncInspectorDrawer() {
  const rail = document.getElementById('inspectorRail');
  if (!rail) return;
  const drawer = inspectorDrawer();
  if (drawer) {
    rail.setAttribute('role', 'dialog');
    rail.setAttribute('aria-modal', 'true');
    if (!rail.contains(document.activeElement)) inspectorTabStops(rail)[0]?.focus();
  } else {
    rail.removeAttribute('role');
    rail.removeAttribute('aria-modal');
    if (inspectorNarrow.matches && !inspectorOpen && rail.contains(document.activeElement)) {
      document.getElementById('inspectorToggle')?.focus();
    } else if (!inspectorNarrow.matches && (document.activeElement.id === 'inspectorToggle'
        || document.activeElement.id === 'inspectorClose'
        || (inspectorOpen && document.activeElement === document.body))) {
      // Drawer-only controls disappear at the wide breakpoint.
      inspectorTabStops(rail)[0]?.focus();
    }
  }
}

function setInspectorOpen(open) {
  inspectorOpen = open;
  const consoleEl = document.querySelector('.console');
  if (consoleEl) consoleEl.dataset.inspector = open ? 'open' : 'closed';
  const toggle = document.getElementById('inspectorToggle');
  if (toggle) toggle.setAttribute('aria-expanded', String(open));
  syncInspectorDrawer();
  if (!open && inspectorNarrow.matches) toggle?.focus();
}

inspectorNarrow.addEventListener('change', syncInspectorDrawer);
document.addEventListener('focusin', event => {
  const drawer = inspectorDrawer();
  if (drawer && !drawer.contains(event.target)) inspectorTabStops(drawer)[0]?.focus();
});
document.addEventListener('keydown', event => {
  const drawer = inspectorDrawer();
  if (!drawer || event.key !== 'Tab') return;
  const stops = inspectorTabStops(drawer);
  const first = stops[0], last = stops[stops.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last?.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first?.focus();
  }
});

function shellHTML() {
  const fields = `
    <h2>Region A</h2>${regionFieldsHTML(0)}
    <h2>Region B</h2>${regionFieldsHTML(1)}
    <h2>Split</h2>${splitFieldHTML()}
    ${videoFieldHTML()}
  `;
  // U22 variant A: the F Showcase 2 shell - a 54 px toolbar (brand, the
  // layout control, connection pill, settings gear), then a main grid of the
  // canvas column (panel card + under-strip, widget strip below) and the
  // 332 px tune rail. No other top-level zones.
  if (variant === 'A') {
    return `<div class="A">
      <div class="console" data-inspector="${inspectorOpen ? 'open' : 'closed'}">
        <header class="toolbar">
          <div class="brand"><span class="brand-mark" aria-hidden="true">TR</span><strong>Studio</strong><small>Desk display</small></div>
          <div class="toolbar-right">
            <label class="debug-switch"><input id="debugSwitch" type="checkbox" checked> Advanced</label>
            <span class="connection-pill" data-device-state="${device.state}">${consoleDeviceStatusHTML()}</span><span id="live-status">${liveStatusText()}</span>
            <button id="settingsGear" type="button" aria-haspopup="true" aria-expanded="${settingsOpen ? 'true' : 'false'}">
              <svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor" fill-rule="evenodd" aria-hidden="true"><path d="M13.41 6.56L15.29 6.75L15.29 9.25L13.41 9.44L12.84 10.81L14.04 12.27L12.27 14.04L10.81 12.84L9.44 13.41L9.25 15.29L6.75 15.29L6.56 13.41L5.19 12.84L3.73 14.04L1.96 12.27L3.16 10.81L2.59 9.44L0.71 9.25L0.71 6.75L2.59 6.56L3.16 5.19L1.96 3.73L3.73 1.96L5.19 3.16L6.56 2.59L6.75 0.71L9.25 0.71L9.44 2.59L10.81 3.16L12.27 1.96L14.04 3.73L12.84 5.19ZM8 5.6a2.4 2.4 0 1 0 0 4.8a2.4 2.4 0 1 0 0-4.8Z"/></svg>
              <span>Settings</span>
            </button>
            ${settingsPopoverHTML()}
          </div>
        </header>
        ${spaceNavHTML()}
        ${activeSpace === 'behavior' ? behaviorViewHTML() : activeSpace === 'sources' ? sourcesViewHTML() : activeSpace === 'system' ? systemViewHTML() : `<aside class="scenes" aria-label="Scene rail">
          <div class="rail-head"><h2>Scenes</h2><span>4 slots</span></div>
          <div class="rail-shell">${sceneSlotsHTML()}</div>
        </aside>
        <main class="main-grid">
          <section class="canvas-col">
            ${underStripHTML()}
            ${modeNoteHTML()}
            <div class="panel-card">
              <div class="canvas-viewport">
                <img id="preview" alt="Desk panel preview">
                ${canvasInteractionHTML()}
                <div class="canvas-banners">
                  ${overrideStripHTML()}
                  <div id="interruptSlot">${interruptStripHTML()}</div>
                </div>
              </div>
            </div>
            <section class="widget-strip" aria-label="Widgets">${addWidgetBarHTML()}</section>
          </section>
          ${tuneRailHTML()}
        </main>`}
        <div class="drawer-scrim" data-drawer-scrim></div>
        ${truthBarHTML()}
        ${advancedPocketHTML()}
        ${whyDrawerHTML()}
      </div>
    </div>`;
  }
  return `<div class="B">
    <div class="toolbar">
      <h1>Reflktive</h1>
      <div class="toolbar-right"><label class="debug-switch"><input id="debugSwitch" type="checkbox" checked> Advanced</label><span class="status-chip">${deviceStatusHTML()}</span><span id="live-status">${liveStatusText()}</span></div>
    </div>
    <div class="stage">
      <div class="canvas-card"><img id="preview" alt="scene preview"></div>
      <div class="inspector">${fields}</div>
    </div>
  </div>`;
}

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
  if (wsClosed || !normalReconciled) {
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
  return index === 0 ? 'Left region' : 'Right region';
}

function normalShellSignature() {
  return JSON.stringify([
    scene.layout,
    normalSelectedIndex(),
    normalPanel,
    normalChooserTarget,
    normalPlacement ? normalPlacement.kind : null,
    normalFullKeep,
    normalMoreOpen,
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
  if (el.dataset && el.dataset.ocTemplate) return `[data-oc-template="${CSS.escape(el.dataset.ocTemplate)}"]`;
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
  const variantCss = document.getElementById('variant-css');
  if (normalCss) normalCss.disabled = false;
  if (variantCss) variantCss.disabled = true;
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

function normalShellHTML() {
  return `<div class="open-canvas" data-selected="${normalSelectedIndex() === null ? '' : normalSelectedIndex()}">
    <div class="oc-titlebar">
      <h1>Reflktive</h1>
      <div class="oc-workspace-links">
        <button type="button" data-oc-space="sources">Sources</button>
        <button type="button" data-oc-space="behavior">Automation</button>
        <label class="oc-debug"><input id="debugSwitch" type="checkbox"> <span>Advanced</span></label>
      </div>
    </div>
    ${normalBannerHTML()}
    <div class="oc-toolbar">
      <div class="oc-actions">
        <label class="oc-scene" for="ocScene"><span>Scene</span><select id="ocScene">
          ${[1, 2, 3, 4].map(slot => `<option value="${slot}" ${slot === selectedSlot() ? 'selected' : ''}>${escapeHTML(sceneName(slot))}${sceneSlots.saved?.[slot - 1] ? '' : ' (empty)'}</option>`).join('')}
        </select></label>
        <button id="ocLayout" type="button" aria-haspopup="dialog" aria-expanded="${normalPanel === 'layout'}">Layout</button>
        <button id="ocAddWidget" type="button" class="oc-primary" aria-haspopup="dialog">Add widget</button>
        <button id="ocUndo" type="button" ${normalHistory.canUndo ? '' : 'disabled'} title="${normalHistory.canUndo ? 'Undo the last change' : 'Nothing to undo'}">Undo</button>
      </div>
      <div class="oc-display">
        <div class="oc-output"><span>On display</span><strong id="ocOutputScene"></strong><small id="ocOutputMode"></small></div>
      </div>
    </div>
    <div class="oc-popover-root">${normalPanel === 'layout' ? normalLayoutHTML() : ''}</div>
    ${normalStatusHTML()}
    ${normalCanvasHTML()}
    ${normalShelfHTML()}
    ${normalSelectedHTML()}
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
    regions = `<button class="oc-region oc-region-full oc-region-empty" type="button" data-oc-add="center">Add a widget to the display</button>`;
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
        <button type="button" data-oc-replace="${index}">Replace…</button>
        <button type="button" data-oc-remove="${index}">Remove</button>
      </div>
    </div>
    ${body}
    ${normalMoreHTML(index, region, spec)}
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
  return normalGenericPanel(index, region, spec);
}

function normalWeatherPanel(index) {
  const templateField = normalFieldByKey(index, 'template');
  const current = normalFieldValue(index, 'template');
  const templates = templateField ? templateField.choices : [];
  return `<div class="oc-selected-grid">
    <div>
      <div class="oc-section-name">Settings</div>
      ${normalSettingsField(index, 'animation')}
      ${normalSettingsField(index, 'showWind')}
    </div>
    <div>
      <div class="oc-section-name">Appearance</div>
      <div class="oc-template-grid" role="group" aria-label="Weather template">
        ${templates.map(template => `<button class="oc-template" type="button" data-oc-template="${escapeHTML(template)}" aria-pressed="${template === current}">
          ${normalTemplateThumbHTML(template)}
          <span>${escapeHTML(template)}</span>
        </button>`).join('')}
      </div>
    </div>
  </div>`;
}

function normalTemplateThumbHTML(template) {
  const src = normalTemplateSrc[template];
  if (src && src !== 'failed') return `<img data-oc-template-thumb="${escapeHTML(template)}" src="${src}" alt="">`;
  return `<span class="oc-thumb-fallback" data-oc-template-thumb="${escapeHTML(template)}" aria-hidden="true"></span>`;
}

function normalClockPanel(index) {
  return `<div class="oc-selected-grid">
    <div>
      <div class="oc-section-name">Settings</div>
      ${normalSettingsField(index, 'format')}
      ${normalSettingsField(index, 'showSeconds')}
      ${normalSettingsField(index, 'showDate')}
    </div>
    <div>
      <div class="oc-section-name">Appearance</div>
      ${normalSettingsField(index, 'style')}
      ${normalSettingsField(index, 'label')}
      ${normalSettingsField(index, 'size')}
    </div>
  </div>`;
}

function normalTimerPanel(index) {
  return `<div class="oc-selected-grid">
    <div>
      <div class="oc-section-name">Timer</div>
      ${normalSettingsField(index, 'minutes')}
      ${normalSettingsField(index, 'label')}
    </div>
    <div>
      <div class="oc-section-name">Direct actions</div>
      ${normalTimerControlsHTML(index)}
    </div>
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
  </div>${known ? '' : '<p class="oc-note">Start, Pause and Reset become available as soon as this timer is saved. A valid change saves automatically.</p>'}`;
}

function normalPhotoPanel(index) {
  const region = scene.regions[index];
  return `<div class="oc-selected-grid">
    <div>
      <div class="oc-section-name">Sample photos</div>
      <div class="oc-photo-picker" role="group" aria-label="Sample photos">
        ${samplePhotos.map((photo, n) => `<button type="button" data-oc-photo-index="${n}"
          aria-pressed="${region.photoIndex === n}" aria-label="${escapeHTML(photo.label)}">
          <img src="/${escapeHTML(photo.file)}" alt="" loading="lazy" draggable="false">
          <span>${escapeHTML(photo.label)}</span>
        </button>`).join('') || '<p>Sample photos unavailable.</p>'}
      </div>
    </div>
    <div>
      <div class="oc-section-name">Appearance</div>
      <div class="oc-field"><span>Fit</span>
        <div class="oc-actions" role="group" aria-label="Photo fit">
          ${SIZE_MODES.map(mode => `<button type="button" data-oc-fit="${mode}" data-oc-fit-region="${index}" aria-pressed="${region.sizeMode === mode}">${({ contain: 'Contain', cover: 'Cover', stretch: 'Stretch', actual: 'Actual pixels' })[mode]}</button>`).join('')}
        </div>
      </div>
    </div>
  </div>`;
}

function normalGenericPanel(index, region, spec) {
  const fields = spec ? spec.settings.slice(0, 3) : [];
  const info = WIDGET_INFO[region.widget];
  return `<div class="oc-selected-grid">
    <div>
      <div class="oc-section-name">Settings</div>
      ${fields.length ? fields.map(field => normalSettingsField(index, field.key)).join('') : `<p class="oc-note">${escapeHTML(info && info.needs ? info.needs : 'This widget has no adjustable settings.')}</p>`}
      ${info && info.needs ? `<p class="oc-note">Setup: ${escapeHTML(info.needs)}</p>` : ''}
    </div>
    <div>
      <div class="oc-section-name">Appearance</div>
      ${normalRegionFieldsHTML(index, region)}
    </div>
  </div>`;
}

function normalMoreHTML(index, region, spec) {
  const essential = normalEssentialKeys(region.widget);
  const remaining = spec ? spec.settings.filter(field => !essential.includes(field.key)) : [];
  const regionFields = normalMoreRegionFieldsHTML(index, region);
  if (!remaining.length && !regionFields) return '';
  return `<details class="oc-more" data-oc-more ${normalMoreOpen ? 'open' : ''}>
    <summary>More settings</summary>
    <div class="oc-more-grid">
      ${remaining.map(field => normalSettingsField(index, field.key)).join('')}
      ${regionFields}
    </div>
  </details>`;
}

function normalEssentialKeys(widget) {
  if (widget === 'weather') return ['template', 'animation', 'showWind'];
  if (widget === 'clock') return ['format', 'showSeconds', 'showDate', 'style', 'label', 'size'];
  if (widget === 'timer') return ['minutes', 'label'];
  if (widget === 'photo') return [];
  const spec = widgetSpecs && widgetSpecs[widget];
  return spec ? spec.settings.slice(0, 3).map(field => field.key) : [];
}

function normalFieldByKey(index, key) {
  if (!scene || !scene.regions[index] || !widgetSpecs) return null;
  const spec = widgetSpecs[scene.regions[index].widget];
  return spec ? (spec.settings.find(field => field.key === key) || null) : null;
}

function normalFieldValue(index, key) {
  const region = scene && scene.regions[index];
  const field = normalFieldByKey(index, key);
  if (!region || !field) return '';
  return Object.prototype.hasOwnProperty.call(region.settings || {}, key) ? region.settings[key] : field.default;
}

function normalSettingsField(index, key) {
  const field = normalFieldByKey(index, key);
  if (!field) return '';
  const value = normalFieldValue(index, key);
  const region = scene.regions[index];
  const staticWeather = region.widget === 'weather' && key === 'animation'
    && (region.settings?.template || 'Default') !== 'Default';
  const inactiveScenery = region.widget === 'weather' && key === 'scenery'
    && !['Austin skyline', 'Austin Capitol'].includes(region.settings?.template);
  const id = `oc-setting-${index}-${field.key}`;
  const error = normalFieldErrors.get(`${index}:${key}`);
  let hint = '';
  if (staticWeather) hint = `<small class="oc-note" id="${id}-hint">This template has no animation.</small>`;
  if (inactiveScenery) {
    hint = `<small class="oc-note" id="${id}-hint">${['Austin skyline', 'Austin Capitol'].includes(region.settings?.template)
      ? 'Scenery only; readings stay live. Night shading is automatic. Austin imagery does not change the weather location.'
      : 'Available with Austin skyline and Austin Capitol.'}</small>`;
  }
  return `<div class="oc-field">
    <label for="${escapeHTML(id)}">${escapeHTML(field.label)}</label>
    ${normalControlHTML(index, field, value, staticWeather || inactiveScenery ? `disabled aria-describedby="${id}-hint"` : '')}
    ${hint}
    <div class="oc-field-error" data-oc-error-region="${index}" data-oc-error-key="${escapeHTML(key)}" ${error ? '' : 'hidden'}>${error ? escapeHTML(error) : ''}</div>
  </div>`;
}

function normalControlHTML(index, field, value, extra = '') {
  const id = `oc-setting-${index}-${field.key}`;
  const attrs = `id="${escapeHTML(id)}" data-oc-setting data-setting-region="${index}" data-setting-key="${escapeHTML(field.key)}" data-setting-type="${field.type}" ${extra}`;
  if (field.type === 'text') {
    return `<input ${attrs} type="text" maxlength="${field.maxLength}" value="${escapeHTML(value)}">`;
  }
  if (field.type === 'number') {
    const min = (field.minimum === null || field.minimum === undefined) ? '' : ` min="${field.minimum}"`;
    const max = (field.maximum === null || field.maximum === undefined) ? '' : ` max="${field.maximum}"`;
    return `<input ${attrs} type="number" step="any"${min}${max} value="${escapeHTML(value)}">`;
  }
  if (field.type === 'choice') {
    return `<select ${attrs}>${field.choices.map(choice => `<option value="${escapeHTML(choice)}" ${choice === value ? 'selected' : ''}>${escapeHTML(choice)}</option>`).join('')}</select>`;
  }
  if (field.type === 'boolean') {
    return `<input ${attrs} type="checkbox" ${value ? 'checked' : ''}>`;
  }
  return '';
}

function normalRegionFieldsHTML(index, region) {
  return `${normalAlignSelectHTML(index, region, 'alignH', 'Horizontal alignment', { start: 'Left', center: 'Center', end: 'Right' })}
    ${normalAlignSelectHTML(index, region, 'alignV', 'Vertical alignment', { start: 'Top', center: 'Center', end: 'Bottom' })}`;
}

function normalAlignSelectHTML(index, region, key, label, words) {
  if (region.widget === 'clock') return '';
  return `<div class="oc-field"><label for="oc-${key}-${index}">${label}</label>
    <select id="oc-${key}-${index}" data-oc-region-field="${key}" data-setting-region="${index}">
      ${ALIGN_VALUES.map(value => `<option value="${value}" ${region[key] === value ? 'selected' : ''}>${words[value]}</option>`).join('')}
    </select>
  </div>`;
}

function normalMoreRegionFieldsHTML(index, region) {
  const parts = [];
  parts.push(normalAlignSelectHTML(index, region, 'alignH', 'Horizontal alignment', { start: 'Left', center: 'Center', end: 'Right' }));
  parts.push(normalAlignSelectHTML(index, region, 'alignV', 'Vertical alignment', { start: 'Top', center: 'Center', end: 'Bottom' }));
  if (FALLBACK_CAPABLE.includes(region.widget)) {
    parts.push(`<div class="oc-field"><label for="oc-fallback-${index}">If unavailable, show</label>
      <select id="oc-fallback-${index}" data-oc-region-field="fallback" data-setting-region="${index}">
        <option value="" ${region.fallback ? '' : 'selected'}>None</option>
        ${FALLBACK_CAPABLE.map(kind => `<option value="${kind}" ${region.fallback === kind ? 'selected' : ''}>${escapeHTML(labelFor(kind))}</option>`).join('')}
      </select>
    </div>`);
  }
  return parts.filter(Boolean).join('');
}

function normalChooserHTML() {
  return `<div class="oc-chooser-scrim" data-oc-chooser-scrim>
    <div class="oc-chooser" role="dialog" aria-modal="true" aria-label="Add widget">
      <div class="oc-chooser-head"><h2>Add widget</h2><button type="button" data-oc-chooser-close>Close</button></div>
      <input id="ocChooserSearch" class="oc-chooser-search" type="search" placeholder="Search widgets" aria-label="Search widgets" value="${escapeHTML(normalChooserQuery)}" autocomplete="off">
      <div id="ocChooserBody">${normalChooserBodyHTML()}</div>
    </div>
  </div>`;
}

function normalChooserBodyHTML() {
  const placement = normalPlacement ? `<div class="oc-placement" role="group" aria-label="Place ${escapeHTML(labelFor(normalPlacement.kind))}">
    <strong>Place ${escapeHTML(labelFor(normalPlacement.kind))}:</strong>
    ${normalPlacementTargets().map(target => `<button type="button" data-oc-place="${target}" data-oc-place-kind="${normalPlacement.kind}">${normalPlacementLabel(target)}</button>`).join('')}
  </div>` : '';
  const matches = normalChooserMatches();
  if (!matches.length) return `${placement}<p class="oc-note" role="status">No widget matches “${escapeHTML(normalChooserQuery.trim())}”.</p>`;
  const everyday = matches.filter(item => NORMAL_EVERYDAY.includes(item.kind));
  const advanced = matches.filter(item => !NORMAL_EVERYDAY.includes(item.kind));
  const group = (title, items, note) => items.length ? `<section class="oc-chooser-group"><h3>${title}</h3>${note ? `<p class="oc-note">${note}</p>` : ''}<div class="oc-chooser-grid">${items.map(normalChooserCardHTML).join('')}</div></section>` : '';
  return `${placement}${group('Everyday', everyday, '')}${group('Advanced widgets', advanced, '')}`;
}

function normalChooserMatches() {
  const terms = normalChooserQuery.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return widgetCatalog().filter(item => {
    const haystack = `${item.label} ${item.kind} ${item.purpose} ${item.needs} ${item.group}`.toLowerCase();
    return terms.every(term => haystack.includes(term));
  });
}

function normalChooserCardHTML(item) {
  return `<button class="oc-choice" type="button" data-oc-pick="${escapeHTML(item.kind)}" aria-pressed="${normalPlacement && normalPlacement.kind === item.kind}">
    <strong>${escapeHTML(item.label)}</strong>
    <span>${escapeHTML(item.purpose)}</span>
    <small>Setup: ${escapeHTML(item.needs)}</small>
  </button>`;
}

function normalPlacementLabel(target) {
  if (target === 'center') return 'Full display';
  return target === 'left' ? 'Left region' : 'Right region';
}

function normalPlacementTargets(fromShelf = false) {
  if (normalChooserTarget !== null) return [normalChooserTarget];
  if (!fromShelf) return ['left', 'center', 'right'];
  if (scene.layout !== 'split') return ['center'];
  return [normalSelectedIndex() === 1 ? 'right' : 'left'];
}

function normalLayoutHTML() {
  const split = scene.layout === 'split';
  const keep = normalFullKeep === 'choose' ? `<div class="oc-popover-row" role="group" aria-label="Keep a region">
    <button type="button" data-oc-keep="left">Keep left</button>
    <button type="button" data-oc-keep="right">Keep right</button>
    <button type="button" data-oc-cancel-keep>Cancel</button>
  </div>` : '';
  return `<div class="oc-popover" role="dialog" aria-label="Layout">
    <div>
      <h3>Layout</h3>
      <div class="oc-popover-row">
        <button type="button" data-oc-layout-split aria-pressed="${split}">Split</button>
        <button type="button" data-oc-layout-full aria-pressed="${scene.layout === 'full'}">Full</button>
      </div>
      ${split ? `<div class="oc-range-row"><label for="ocSplitPercent">Divider</label><span id="ocSplitLabel">${Number(scene.split.percent) || 50}%</span></div>
        <input id="ocSplitPercent" data-oc-split-percent type="range" min="20" max="80" step="1" value="${Number(scene.split.percent) || 50}" aria-label="Split divider percentage">` : '<p class="oc-note">Split the display to adjust the divider.</p>'}
      ${keep}
      <div class="oc-popover-row" style="margin-top:12px"><button type="button" data-oc-cancel-popover>Close</button></div>
    </div>
  </div>`;
}

function normalBannerHTML() {
  if (!normalBanner) return '<div class="oc-banner" id="ocBanner" role="status" hidden></div>';
  const actions = {
    retry: '<button type="button" data-oc-banner-action="retry">Retry</button><button type="button" data-oc-banner-action="revert">Revert field</button>',
    revert: '<button type="button" data-oc-banner-action="revert">Review current scene</button>',
    debug: '<button type="button" data-oc-banner-action="debug">Open Advanced</button><button type="button" data-oc-banner-action="retry">Retry</button>',
    dismiss: '<button type="button" data-oc-banner-action="dismiss">Dismiss</button>',
    none: '',
  }[normalBanner.action] || '';
  return `<div class="oc-banner" id="ocBanner" role="alert"><span>${escapeHTML(normalBanner.message)}</span><span>${actions}</span></div>`;
}

function normalOpId() {
  if (window.crypto && typeof window.crypto.randomUUID === 'function') return window.crypto.randomUUID();
  return `n-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function normalEnqueue(payload, meta = {}) {
  if (normalCommitInFlight) {
    if (meta.mergeKey) {
      normalCommitQueue = normalCommitQueue.filter(item => item.payload.mergeKey !== meta.mergeKey);
    }
    normalCommitQueue.push({ payload, meta });
    if (normalCommitQueue.length > 20) normalCommitQueue.shift();
    return;
  }
  normalSend(payload, meta);
}

function normalSend(payload, meta) {
  if (wsClosed || !normalReconciled || !ws || ws.readyState !== WebSocket.OPEN) {
    normalBanner = { message: 'Reconnecting to Studio. This change was not sent.', action: 'dismiss' };
    patchNormalBanner();
    return;
  }
  payload.revision = normalRevision;
  normalCommitInFlight = { opId: payload.opId, meta, payload };
  normalStatus.pending = true;
  normalBanner = null;
  wsPendingMutations.push({ kind: 'normal', opId: payload.opId });
  ws.send(JSON.stringify(payload));
  patchNormalStatus();
  patchNormalBanner();
}

function normalProcessQueue() {
  if (normalCommitInFlight || !normalCommitQueue.length) return;
  const next = normalCommitQueue.shift();
  normalSend(next.payload, next.meta);
}

function normalCommit(op, meta = {}) {
  if (wsClosed || !normalReconciled || !ws || ws.readyState !== WebSocket.OPEN) {
    normalBanner = { message: 'Reconnecting to Studio. This change was not sent.', action: 'dismiss' };
    patchNormalBanner();
    return false;
  }
  const payload = { type: 'normalCommit', opId: normalOpId(), revision: normalRevision, slot: selectedSlot(), op };
  if (meta.mergeKey) payload.mergeKey = meta.mergeKey;
  normalEnqueue(payload, meta);
  return true;
}

function normalActivate(slot) {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  normalEnqueue({ type: 'normalCommit', opId: normalOpId(), revision: normalRevision, slot: selectedSlot(), activateSlot: slot }, {});
}

function normalUndo() {
  if (!normalHistory.canUndo || !ws || ws.readyState !== WebSocket.OPEN) return;
  normalEnqueue({ type: 'normalUndo', opId: normalOpId(), revision: normalRevision }, {});
}

function handleNormalReply(msg) {
  const inFlight = normalCommitInFlight;
  if (!inFlight || inFlight.opId !== msg.opId) return;
  const staleReply = msg.compositionRevision !== undefined
    && msg.compositionRevision < normalRevision;
  normalCommitInFlight = null;
  normalStatus.pending = false;
  if (msg.error) {
    normalAfterCommit = null;
    normalPendingDebugToggle = false;
    normalCommitQueue = [];
    const code = msg.code;
    if (code === 'unsaved-debug-draft') {
      normalRetry = { payload: { ...inFlight.payload }, meta: inFlight.meta };
      normalBanner = { message: msg.error, action: 'debug' };
    } else if (code === 'stale-revision') {
      normalRetry = { payload: { ...inFlight.payload }, meta: inFlight.meta };
      normalBanner = { message: msg.error, action: 'retry' };
    } else if (code === 'persistence-failed') {
      normalRetry = { payload: { ...inFlight.payload }, meta: inFlight.meta };
      normalBanner = { message: msg.error, action: 'retry' };
    } else {
      normalBanner = { message: msg.error, action: 'dismiss' };
      if (inFlight.meta && inFlight.meta.setting) {
        normalSetFieldError(inFlight.meta.setting.region, inFlight.meta.setting.key, msg.error);
      }
    }
    patchNormalStatus();
    patchNormalBanner();
    return;
  }
  if (!staleReply) {
    normalRevision = msg.compositionRevision !== undefined ? msg.compositionRevision : (msg.revision !== undefined ? msg.revision : normalRevision);
    if (msg.history) normalHistory = msg.history;
    normalBanner = null;
    normalRetry = null;
  }
  if (inFlight.meta && inFlight.meta.setting) {
    normalClearFieldError(inFlight.meta.setting.region, inFlight.meta.setting.key);
  }
  const after = (inFlight.meta && inFlight.meta.after) || normalAfterCommit;
  normalAfterCommit = null;
  normalProcessQueue();
  if (!normalCommitInFlight && !normalCommitQueue.length) {
    if (normalPendingDebugToggle) {
      const remember = normalPendingDebugToggle === 'remember';
      normalPendingDebugToggle = false;
      setDebugMode(true, remember);
      return;
    }
  }
  patchNormalState();
  if (after) after();
}

function normalRetryLast() {
  if (!normalRetry) return;
  const retry = normalRetry;
  const setting = retry.meta && retry.meta.setting;
  const targetChanged = retry.payload.slot !== selectedSlot()
    || (setting && (!scene || !scene.regions[setting.region] || scene.regions[setting.region].widget !== setting.widget));
  if (targetChanged) {
    normalRetry = null;
    normalBanner = { message: 'The target changed. Review the current scene before trying again.', action: 'revert' };
    patchNormalBanner();
    return;
  }
  normalRetry = null;
  normalBanner = null;
  retry.payload.opId = normalOpId();
  retry.payload.revision = normalRevision;
  normalEnqueue(retry.payload, retry.meta);
  patchNormalBanner();
}

function normalRestoreField(setting) {
  normalClearFieldError(setting.region, setting.key);
  const el = document.querySelector(`[data-oc-setting][data-setting-region="${setting.region}"][data-setting-key="${CSS.escape(setting.key)}"]`);
  if (!el) return;
  const value = normalFieldValue(setting.region, setting.key);
  if (el.type === 'checkbox') el.checked = !!value;
  else el.value = String(value);
}

function normalRevertLast() {
  if (normalRetry && normalRetry.meta && normalRetry.meta.setting) {
    normalRestoreField(normalRetry.meta.setting);
  }
  normalRetry = null;
  normalBanner = null;
  normalPending = null;
  patchNormalState();
}

function normalParseField(el, region, key) {
  const field = normalFieldByKey(region, key);
  if (!field) return { ok: false, message: 'This setting is not available.' };
  let value;
  if (field.type === 'boolean') value = !!el.checked;
  else if (field.type === 'number') {
    const raw = String(el.value).trim();
    if (raw === '') return { ok: false, message: 'Enter a number.' };
    value = Number(raw);
    if (!Number.isFinite(value)) return { ok: false, message: 'Enter a number.' };
    if (field.minimum !== null && field.minimum !== undefined && value < field.minimum) {
      return { ok: false, message: `Must be at least ${field.minimum}.` };
    }
    if (field.maximum !== null && field.maximum !== undefined && value > field.maximum) {
      return { ok: false, message: `Must be at most ${field.maximum}.` };
    }
  } else {
    value = String(el.value);
    if (field.type === 'text' && value.trim() === '') {
      if (field.default !== '') return { ok: false, message: 'Enter a value.' };
      value = '';
    }
    if (field.maxLength && value.length > field.maxLength) {
      return { ok: false, message: `Must be at most ${field.maxLength} characters.` };
    }
    if (field.pattern && !new RegExp(field.pattern).test(value)) {
      return { ok: false, message: 'This value has an unsupported format.' };
    }
  }
  return { ok: true, value };
}

function normalScheduleSetting(el) {
  const region = Number(el.dataset.settingRegion);
  const key = el.dataset.settingKey;
  const parsed = normalParseField(el, region, key);
  if (!parsed.ok) {
    if (normalPending && normalPending.el === el) {
      if (normalPending.timer) clearTimeout(normalPending.timer);
      normalPending = null;
    }
    normalSetFieldError(region, key, parsed.message);
    return false;
  }
  normalClearFieldError(region, key);
  if (!el.dataset.ocGesture) el.dataset.ocGesture = String(++normalGestureSeq);
  const mergeKey = `setting:${region}:${key}:${el.dataset.ocGesture}`;
  if (normalPending && normalPending.timer) clearTimeout(normalPending.timer);
  normalPending = { el, region, key, value: parsed.value, mergeKey, timer: null };
  normalPending.timer = setTimeout(() => normalCommitSetting(el, false), NORMAL_SETTING_DEBOUNCE_MS);
  return true;
}

function normalCommitSetting(el, final) {
  let pending = normalPending && normalPending.el === el ? normalPending : null;
  if (!pending) {
    const region = Number(el.dataset.settingRegion);
    const key = el.dataset.settingKey;
    const parsed = normalParseField(el, region, key);
    if (!parsed.ok) {
      normalSetFieldError(region, key, parsed.message);
      return false;
    }
    if (!el.dataset.ocGesture) el.dataset.ocGesture = String(++normalGestureSeq);
    pending = { el, region, key, value: parsed.value, mergeKey: `setting:${region}:${key}:${el.dataset.ocGesture}`, timer: null };
  }
  if (pending.timer) clearTimeout(pending.timer);
  if (normalPending === pending) normalPending = null;
  if (final) delete el.dataset.ocGesture;
  const sent = normalCommit(
    { type: 'setWidgetSetting', region: pending.region, key: pending.key, value: pending.value },
    { mergeKey: pending.mergeKey, setting: { region: pending.region, key: pending.key, el, widget: scene.regions[pending.region]?.widget } },
  );
  if (!sent) {
    // Offline: keep the unfinished input and its parsed value visible. It is
    // never reported as saved and is not replayed automatically.
    normalPending = { ...pending, timer: null };
  }
  return sent;
}

function normalFlushPending() {
  if (!normalPending) return 'none';
  const pending = normalPending;
  if (pending.timer) clearTimeout(pending.timer);
  const ok = normalCommitSetting(pending.el, true);
  if (!ok) return wsClosed ? 'offline' : 'invalid';
  return 'sent';
}

function normalCancelPending() {
  if (normalPending && normalPending.timer) clearTimeout(normalPending.timer);
  if (normalPending && normalPending.el) {
    delete normalPending.el.dataset.ocGesture;
    normalClearFieldError(normalPending.region, normalPending.key);
  }
  normalPending = null;
}

function normalSetFieldError(region, key, message) {
  normalFieldErrors.set(`${region}:${key}`, message);
  document.querySelectorAll(`[data-oc-error-region="${region}"][data-oc-error-key="${CSS.escape(key)}"]`).forEach(el => {
    el.hidden = false;
    el.textContent = message;
  });
}

function normalClearFieldError(region, key) {
  normalFieldErrors.delete(`${region}:${key}`);
  document.querySelectorAll(`[data-oc-error-region="${region}"][data-oc-error-key="${CSS.escape(key)}"]`).forEach(el => {
    el.hidden = true;
    el.textContent = '';
  });
}

function normalOpenChooser(target = null) {
  const open = () => {
    normalReturnFocusEl = normalPanel === 'layout' ? document.getElementById('ocLayout') : document.activeElement;
    normalReturnFocusSelector = normalReturnFocusEl?.id ? `#${CSS.escape(normalReturnFocusEl.id)}` : '#ocAddWidget';
    normalPanel = 'chooser';
    normalChooserTarget = target;
    normalChooserQuery = '';
    normalPlacement = null;
    normalFullKeep = null;
    normalShellKeyValue = null;
    renderNormal();
    document.getElementById('ocChooserSearch')?.focus();
  };
  const flushed = normalFlushPending();
  if (flushed === 'sent') { normalAfterCommit = open; return; }
  if (flushed === 'invalid') normalCancelPending();
  open();
}

function normalOpenLayout() {
  const open = () => {
    normalReturnFocusEl = document.activeElement;
    normalReturnFocusSelector = '#ocLayout';
    normalPanel = 'layout';
    normalPlacement = null;
    normalFullKeep = null;
    normalChooserTarget = null;
    normalShellKeyValue = null;
    renderNormal();
  };
  const flushed = normalFlushPending();
  if (flushed === 'sent') { normalAfterCommit = open; return; }
  if (flushed === 'invalid') normalCancelPending();
  open();
}

let normalReturnFocusEl = null;

function normalClosePanels() {
  normalPanel = null;
  normalPlacement = null;
  normalFullKeep = null;
  normalChooserTarget = null;
  normalChooserQuery = '';
  normalShellKeyValue = null;
  renderNormal();
  if (normalReturnFocusEl && normalReturnFocusEl.isConnected) normalReturnFocusEl.focus();
  else if (normalReturnFocusSelector) document.querySelector(normalReturnFocusSelector)?.focus();
  normalReturnFocusEl = null;
  normalReturnFocusSelector = null;
}

function normalSelectRegion(index) {
  const select = () => {
    selectedRegion = index;
    normalPanel = null;
    normalChooserTarget = null;
    normalShellKeyValue = null;
    renderNormal();
  };
  const flushed = normalFlushPending();
  if (flushed === 'sent') { normalAfterCommit = select; return; }
  if (flushed === 'invalid') normalCancelPending();
  select();
}

function normalPickWidget(kind, fromShelf = false) {
  if (fromShelf && kind === 'photo') { normalPlaceWidget(kind, 'center', true); return; }
  const targets = normalPlacementTargets(fromShelf);
  if (targets.length > 1) {
    normalPlacement = { kind, fromShelf };
    normalShellKeyValue = null;
    renderNormal();
    document.querySelector('[data-oc-place]')?.focus();
    return;
  }
  normalPlaceWidget(kind, targets[0], fromShelf);
}

function normalApplyPlacement(op, target) {
  normalPanel = null;
  normalPlacement = null;
  normalChooserTarget = null;
  normalShellKeyValue = null;
  selectedRegion = target === 'right' ? 1 : 0;
  renderNormal();
  normalCommit(op, {});
}

function normalPlaceWidget(widget, target, quick = false) {
  const region = target === 'right' ? 1 : 0;
  const changesLayout = scene.layout === 'split' ? target === 'center' : target !== 'center';
  const op = changesLayout ? { type: 'dropWidget', widget, target } : { type: 'setWidget', region, widget };
  if (quick) op.quick = true;
  normalApplyPlacement(op, target);
}

function normalSplitAction() {
  if (scene.layout === 'split') { normalClosePanels(); return; }
  normalOpenChooser(scene.layout === 'full' ? 'right' : 'left');
}

function normalFullAction() {
  if (scene.layout === 'empty') { normalOpenChooser('center'); return; }
  if (scene.layout !== 'split') { normalClosePanels(); return; }
  const occupied = [0, 1].filter(index => scene.regions[index]);
  if (occupied.length > 1) {
    normalFullKeep = 'choose';
    normalShellKeyValue = null;
    renderNormal();
    return;
  }
  const keep = occupied[0] === 1 ? 'right' : 'left';
  normalPanel = null;
  normalFullKeep = null;
  normalShellKeyValue = null;
  renderNormal();
  normalCommit({ type: 'setLayout', layout: 'full', keep }, {});
}

function normalKeepFull(side) {
  normalFullKeep = null;
  normalPanel = null;
  normalShellKeyValue = null;
  renderNormal();
  normalCommit({ type: 'setLayout', layout: 'full', keep: side }, {});
}

function normalActivateScene(slot) {
  normalPanel = null;
  normalFullKeep = null;
  normalChooserTarget = null;
  normalShellKeyValue = null;
  renderNormal();
  normalActivate(slot);
}

function normalRemove() {
  const index = normalSelectedIndex();
  if (index === null) return;
  normalCommit({ type: 'removeWidget', region: index }, {});
}

function normalTemplateSelect(template) {
  const index = normalSelectedIndex();
  if (index === null) return;
  normalCommit({ type: 'setWidgetSetting', region: index, key: 'template', value: template }, {});
}

function normalRangeInput(el) {
  const value = Number(el.value);
  const card = document.querySelector('.oc-canvas-card');
  if (card) card.style.setProperty('--oc-split', `${value}%`);
  const label = document.getElementById('ocSplitLabel');
  if (label) label.textContent = `${value}%`;
  if (!el.dataset.ocGesture) el.dataset.ocGesture = String(++normalGestureSeq);
  const mergeKey = `split:${el.dataset.ocGesture}`;
  const now = Date.now();
  if (now - normalRangeLast >= NORMAL_RANGE_COMMIT_MS) {
    normalRangeLast = now;
    normalCommit({ type: 'setSplitPercent', percent: value }, { mergeKey });
  }
  clearTimeout(normalRangeTimer);
  normalRangeTimer = setTimeout(() => {
    normalCommit({ type: 'setSplitPercent', percent: value }, { mergeKey });
    delete el.dataset.ocGesture;
  }, 160);
}

function normalRangeFinal(el) {
  // A range fires change on every keyboard step and once on drag release.
  // It must not end the gesture: the debounce timer does that after the
  // last step, so one drag or key run is one Undo entry.
  const value = Number(el.value);
  if (!el.dataset.ocGesture) el.dataset.ocGesture = String(++normalGestureSeq);
  normalCommit(
    { type: 'setSplitPercent', percent: value },
    { mergeKey: `split:${el.dataset.ocGesture}` },
  );
}

function normalRegionFieldChange(el) {
  const region = Number(el.dataset.settingRegion);
  const field = el.dataset.ocRegionField;
  const value = el.value;
  const ops = {
    alignH: { type: 'setAlignH', region, alignH: value },
    alignV: { type: 'setAlignV', region, alignV: value },
    fallback: { type: 'setRegionFallback', region, value },
  };
  if (ops[field]) normalCommit(ops[field], {});
}

function normalTimerAction(action) {
  const region = normalSelectedIndex();
  if (region === null) return;
  sendOp({ type: 'timerControl', region, action });
}

function normalFit(mode) {
  const region = normalSelectedIndex();
  if (region === null) return;
  normalCommit({ type: 'setSizeMode', region, sizeMode: mode }, {});
}

function normalClick(event) {
  const target = event.target.closest ? event.target.closest('button, [data-oc-chooser-scrim], [data-oc-region]') : null;
  if (!target) return;
  if (target.dataset.ocChooserScrim !== undefined && event.target === target) { normalClosePanels(); return; }
  if (target.dataset.ocRegion !== undefined) {
    const index = Number(target.dataset.ocRegion);
    normalSelectRegion(index);
    if (!scene.regions[index]) normalOpenChooser(index === 0 ? 'left' : 'right');
    return;
  }
  if (target.dataset.ocAdd) { normalOpenChooser(target.dataset.ocAdd); return; }
  if (target.dataset.ocShelfKind) { normalPickWidget(target.dataset.ocShelfKind, true); return; }
  if (target.id === 'ocAddWidget') { normalOpenChooser(null); return; }
  if (target.id === 'ocLayout') { normalOpenLayout(); return; }
  if (target.id === 'ocUndo') { normalUndo(); return; }
  if (target.dataset.ocSpace) {
    variant = 'A';
    setSpace(target.dataset.ocSpace);
    setDebugMode(true, false);
    return;
  }
  if (target.id === 'ocStopVideo') { sendOp({ type: 'stopVideo' }); return; }
  if (target.dataset.ocReplace !== undefined) {
    normalOpenChooser(scene.layout === 'full' ? 'center' : target.dataset.ocReplace === '0' ? 'left' : 'right'); return;
  }
  if (target.dataset.ocPhotoIndex !== undefined) {
    normalCommit({ type: 'setPhotoIndex', region: normalSelectedIndex(), photoIndex: Number(target.dataset.ocPhotoIndex) }, {}); return;
  }
  if (target.dataset.ocRemove !== undefined) { normalRemove(); return; }
  if (target.dataset.ocTemplate) { normalTemplateSelect(target.dataset.ocTemplate); return; }
  if (target.dataset.ocFit) { normalFit(target.dataset.ocFit); return; }
  if (target.dataset.ocTimer) { normalTimerAction(target.dataset.ocTimer); return; }
  if (target.dataset.ocLayoutSplit !== undefined) { normalSplitAction(); return; }
  if (target.dataset.ocLayoutFull !== undefined) { normalFullAction(); return; }
  if (target.dataset.ocKeep) { normalKeepFull(target.dataset.ocKeep); return; }
  if (target.dataset.ocCancelKeep !== undefined) { normalFullKeep = null; normalShellKeyValue = null; renderNormal(); return; }
  if (target.dataset.ocCancelPopover !== undefined) { normalClosePanels(); return; }
  if (target.dataset.ocChooserClose !== undefined) { normalClosePanels(); return; }
  if (target.dataset.ocPick) { normalPickWidget(target.dataset.ocPick); return; }
  if (target.dataset.ocPlace && target.dataset.ocPlaceKind) { normalPlaceWidget(target.dataset.ocPlaceKind, target.dataset.ocPlace, normalPlacement?.fromShelf); return; }
  if (target.dataset.ocBannerAction) {
    const action = target.dataset.ocBannerAction;
    if (action === 'retry') normalRetryLast();
    else if (action === 'revert') normalRevertLast();
    else if (action === 'debug') setDebugMode(true);
    else { normalBanner = null; normalRetry = null; patchNormalBanner(); }
    return;
  }
}

function normalInput(event) {
  const el = event.target;
  if (el.id === 'ocChooserSearch') {
    normalChooserQuery = el.value;
    const body = document.getElementById('ocChooserBody');
    if (body) body.innerHTML = normalChooserBodyHTML();
    return;
  }
  if (el.dataset && el.dataset.ocSplitPercent !== undefined) { normalRangeInput(el); return; }
  if (el.dataset && el.dataset.ocSetting !== undefined && (el.dataset.settingType === 'text' || el.dataset.settingType === 'number')) {
    normalScheduleSetting(el);
  }
}

function normalChange(event) {
  const el = event.target;
  if (el.id === 'debugSwitch') { setDebugMode(el.checked); return; }
  if (el.dataset && el.dataset.ocSplitPercent !== undefined) { normalRangeFinal(el); return; }
  if (el.id === 'ocScene') { normalActivateScene(Number(el.value)); return; }
  if (el.dataset && el.dataset.ocRegionField) { normalRegionFieldChange(el); return; }
  if (el.dataset && el.dataset.ocSetting !== undefined) {
    if (el.dataset.settingType === 'select-one' || el.tagName === 'SELECT' || el.type === 'checkbox') {
      normalCommitSetting(el, true);
    } else {
      normalFlushPending();
    }
  }
}

function normalBlur(event) {
  const el = event.target;
  if (!el.dataset || el.dataset.ocSetting === undefined) return;
  if (el.dataset.settingType === 'text' || el.dataset.settingType === 'number') normalFlushPending();
}

function normalKeydown(event) {
  if (event.key === 'Escape') {
    if (normalPanel) { event.preventDefault(); normalClosePanels(); return; }
    if (normalPending) { event.preventDefault(); normalCancelPending(); event.target.blur(); return; }
  }
  if (event.key === 'Enter' && event.target.dataset && event.target.dataset.ocSetting !== undefined) {
    const type = event.target.dataset.settingType;
    if (type === 'text' || type === 'number') {
      event.preventDefault();
      normalFlushPending();
      event.target.blur();
      return;
    }
  }
  if (event.key === 'Tab' && normalPanel === 'chooser') {
    const dialog = document.querySelector('.oc-chooser');
    if (!dialog) return;
    const stops = Array.from(dialog.querySelectorAll('button, input, select, textarea, a[href], [tabindex]'))
      .filter(el => !el.disabled && el.tabIndex >= 0 && el.getClientRects().length);
    if (!stops.length) return;
    const first = stops[0];
    const last = stops[stops.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }
}

function normalToggle(event) {
  if (event.target.matches && event.target.matches('[data-oc-more]')) normalMoreOpen = event.target.open;
}

function wireNormalDrag(root) {
  const canvas = root.querySelector('.oc-region-layer');
  const highlight = canvas.querySelector('.oc-drop-target');
  let drag;
  const clear = () => { highlight.hidden = true; };
  const destination = event => {
    const { left, width } = canvas.getBoundingClientRect();
    const ratio = (event.clientX - left) / width;
    const split = scene.layout === 'split' ? scene.split.percent / 100 : 0.5;
    const edge = scene.layout === 'split' ? SPLIT_CENTER_BAND / 2 : 0.16;
    if (scene.layout === 'empty' || Math.abs(ratio - split) <= edge) return 'center';
    return ratio < split ? 'left' : 'right';
  };
  root.addEventListener('dragstart', event => {
    const source = event.target.closest('[draggable="true"]');
    if (!source || wsClosed || !normalReconciled || (normalPanel && normalPanel !== 'layout')) {
      event.preventDefault();
      return;
    }
    const widget = source.dataset.ocShelfKind;
    drag = { widget, region: Number(source.dataset.ocRegion), revision: normalRevision };
    event.dataTransfer.setData('text/plain', widget || 'Studio widget');
    event.dataTransfer.effectAllowed = widget ? 'copy' : 'move';
  });
  canvas.addEventListener('dragover', event => {
    if (!drag || wsClosed || drag.revision !== normalRevision) { clear(); return; }
    event.preventDefault();
    const target = destination(event);
    highlight.dataset.target = target;
    highlight.textContent = normalPlacementLabel(target);
    highlight.hidden = false;
    event.dataTransfer.dropEffect = drag.widget ? 'copy' : 'move';
  });
  canvas.addEventListener('dragleave', event => {
    if (!canvas.contains(event.relatedTarget)) clear();
  });
  canvas.addEventListener('drop', event => {
    if (!drag || wsClosed || drag.revision !== normalRevision) return;
    event.preventDefault();
    const target = destination(event);
    const { widget, region } = drag;
    drag = null;
    clear();
    if (widget) normalPlaceWidget(widget, target, true);
    else if (scene.layout === 'full' && target !== 'center') {
      normalApplyPlacement({ type: 'setLayout', layout: 'split', keep: target }, target);
    } else if (scene.layout === 'split' && target !== (region === 0 ? 'left' : 'right')) {
      normalApplyPlacement({ type: 'moveWidget', source: region, target }, target);
    }
  });
  root.addEventListener('dragend', () => { drag = null; clear(); });
}

function wireNormal() {
  const root = document.querySelector('.open-canvas');
  if (!root) return;
  root.addEventListener('click', normalClick);
  root.addEventListener('input', normalInput);
  root.addEventListener('change', normalChange);
  root.addEventListener('blur', normalBlur, true);
  root.addEventListener('keydown', normalKeydown);
  root.addEventListener('toggle', normalToggle, true);
  wireNormalDrag(root);
  patchNormalThumbs();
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
  patchNormalCanvasNotice();
  const undo = document.getElementById('ocUndo');
  if (undo) undo.disabled = !normalHistory.canUndo || wsClosed;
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
  const paused = wsClosed || !normalReconciled;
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
    const template = el.dataset.ocTemplateThumb;
    const src = normalTemplateSrc[template];
    if (src && src !== 'failed') {
      if (el.tagName !== 'IMG') {
        const img = document.createElement('img');
        img.dataset.ocTemplateThumb = template;
        img.alt = '';
        img.src = src;
        el.replaceWith(img);
      } else if (el.src !== src) el.src = src;
    } else if (!src) {
      normalEnsureTemplateThumb(template);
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

function normalEnsureTemplateThumb(template) {
  if (normalTemplateSrc[template] || normalTemplatePending[template]) return;
  normalTemplatePending[template] = true;
  fetch(`/normal-widget-thumbnails/weather?template=${encodeURIComponent(template)}`, { cache: 'no-store' })
    .then(response => { if (!response.ok) throw new Error(`status ${response.status}`); return response.blob(); })
    .then(blob => { normalTemplateSrc[template] = URL.createObjectURL(blob); })
    .catch(() => { normalTemplateSrc[template] = 'failed'; })
    .finally(() => { normalTemplatePending[template] = false; patchNormalThumbs(); });
}


function render() {
  if (!scene) return;
  document.body.dataset.ui = debugMode ? 'debug' : 'normal';
  const normalCss = document.getElementById('normal-css');
  const variantCss = document.getElementById('variant-css');
  if (normalCss) normalCss.disabled = debugMode;
  if (variantCss) variantCss.disabled = !debugMode;
  if (!debugMode) {
    renderNormal();
    return;
  }
  document.getElementById('variant-css').href = variant === 'A' ? '/static/console.css' : '/static/workbench.css';
  syncThumbnails();
  document.querySelectorAll('#variant-switch [data-variant]').forEach(button => {
    const active = button.dataset.variant === variant;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
  reconcilePreview();
  const drawerFocus = document.activeElement?.closest('#inspectorRail') ? document.activeElement.id : null;
  const pvFocus = document.activeElement && document.activeElement.closest && document.activeElement.closest('#previewState')
    ? (document.activeElement.dataset.previewState || '') : null;
  document.getElementById('app').innerHTML = shellHTML();
  if (pvFocus) document.querySelector(`#previewState [data-preview-state="${CSS.escape(pvFocus)}"]`)?.focus();
  patchPreview();
  wireControls();
  if (drawerFocus) document.getElementById(drawerFocus)?.focus();
  syncInspectorDrawer();
  // The shell just rendered the bar from the current state, so record what
  // it shows; the next message only patches it if something visible changed.
  truthSignature = truthSignatureNow();
}

function wireVideoControls() {
  const videoFile = document.getElementById('videoFile');
  if (!videoFile) return;
  if (videoDecoder.ready === null && !videoDecoderCheckPending) refreshVideoDecoder();
  const recheck = document.getElementById('recheckVideoDecoder');
  if (recheck) recheck.onclick = refreshVideoDecoder;
  const cancel = document.getElementById('cancelVideoSelection');
  if (cancel) cancel.onclick = cancelVideoSelection;
  videoFile.onchange = e => {
    const file = e.target.files && e.target.files[0];
    if (file) stageSelectedFile(file);
  };
  const start = document.getElementById('startVideo');
  if (start) start.onclick = () => {
    if (staged) sendOp({ type: 'startVideo', media_id: staged.media_id });
  };
  const stop = document.getElementById('stopVideo');
  if (stop) stop.onclick = () => {
    staged = null;
    sendOp({ type: 'stopVideo' });
  };
}

function wireWorkbenchControls() {
  [0, 1].forEach(i => {
    const widget = document.getElementById(`widget-${i}`);
    if (widget) widget.onchange = e => sendOp({ type: 'setWidget', region: i, widget: e.target.value });
    const sizeMode = document.getElementById(`sizemode-${i}`);
    if (sizeMode) sizeMode.onchange = e => sendOp({ type: 'setSizeMode', region: i, sizeMode: e.target.value });
    const alignH = document.getElementById(`alignh-${i}`);
    if (alignH) alignH.onchange = e => sendOp({ type: 'setAlignH', region: i, alignH: e.target.value });
    const alignV = document.getElementById(`alignv-${i}`);
    if (alignV) alignV.onchange = e => sendOp({ type: 'setAlignV', region: i, alignV: e.target.value });
    const photoSelect = document.getElementById(`photoindex-${i}`);
    if (photoSelect) {
      photoSelect.onchange = e => sendOp({ type: 'setPhotoIndex', region: i, photoIndex: +e.target.value });
    }
  });
  wireVideoControls();
}

const SPLIT_CENTER_BAND = 0.28; // keep equal to .split-interaction .target-center in console.css

function dropTargetForEvent(event) {
  if (scene.layout === 'empty') return 'center';
  const interaction = document.getElementById('canvasInteraction');
  if (!interaction) return 'center';
  const rect = interaction.getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
  if (scene.layout === 'full') {
    if (ratio < 0.34) return 'left';
    if (ratio > 0.66) return 'right';
    return 'center';
  }
  // The middle band (36% to 64%, the visible center zone) replaces both
  // halves for a palette drag and a slot move alike.
  if (Math.abs(ratio - 0.5) < SPLIT_CENTER_BAND / 2) return 'center';
  return ratio < 0.5 ? 'left' : 'right';
}

function showDropTarget(target) {
  document.querySelectorAll('#canvasInteraction .canvas-drop-zone').forEach(zone => {
    zone.classList.toggle('active', zone.dataset.dropTarget === target);
  });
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

function wireConsoleControls() {
  wireTimerControls();
  wireBehavior();
  wireSources();
  document.getElementById('refreshWhy')?.addEventListener('click', () => refreshWhy());
  const save = document.getElementById('saveScene');
  if (save) save.onclick = () => sendOp({ type: 'saveScene' });
  const discard = document.getElementById('discardScene');
  if (discard) discard.onclick = () => sendOp({ type: 'discardScene' });
  document.querySelectorAll('[data-alert-setting]').forEach(box => {
    box.onchange = () => sendOp({ type: 'setDisplaySetting', key: box.dataset.alertSetting, value: box.checked });
  });

  // U22: the settings gear popover and the Advanced pocket it opens.
  const gear = document.getElementById('settingsGear');
  if (gear) gear.onclick = () => {
    settingsOpen = !settingsOpen;
    render();
  };
  const advancedOpenButton = document.getElementById('advancedOpen');
  if (advancedOpenButton) advancedOpenButton.onclick = openAdvanced;
  const advancedClose = document.getElementById('advancedClose');
  if (advancedClose) advancedClose.onclick = () => {
    advancedOpen = false;
    render();
  };

  // Drives the whole U13 strip after every shell rebuild: an interrupt
  // transition can land before the first render() exists to receive it, so
  // the shell must re-derive the strip (and fetch missing names) here too.
  updateInterruptSlot();

  wireSceneRail();
  wireTruthBar();
  const inspectorToggle = document.getElementById('inspectorToggle');
  if (inspectorToggle) inspectorToggle.onclick = () => setInspectorOpen(!inspectorOpen);
  document.getElementById('inspectorClose')?.addEventListener('click', () => setInspectorOpen(false));
  document.querySelector('[data-drawer-scrim]')?.addEventListener('click', () => setInspectorOpen(false));
  document.querySelectorAll('.mode-switch [data-mode]').forEach(button => {
    button.onclick = () => setMode(button.dataset.mode);
  });

  wireVideoControls();

  [0, 1].forEach(i => {
    const fallback = document.getElementById(`fallback-${i}`);
    if (fallback) fallback.onchange = e => sendOp({ type: 'setRegionFallback', region: i, value: e.target.value });
    const photoSelect = document.getElementById(`photoindex-${i}`);
    if (photoSelect) {
      photoSelect.onchange = e => sendOp({ type: 'setPhotoIndex', region: i, photoIndex: +e.target.value });
    }
  });

  document.querySelectorAll('[data-remove-region]').forEach(button => {
    button.onclick = () => sendOp({ type: 'removeWidget', region: +button.dataset.removeRegion });
  });

  document.querySelectorAll('[data-fit]').forEach(button => {
    button.onclick = () => sendOp({ type: 'setSizeMode', region: +button.dataset.region, sizeMode: button.dataset.fit });
  });
  document.querySelectorAll('.align-pad [data-align-h]').forEach(button => {
    button.onclick = () => {
      sendOp({ type: 'setAlignH', region: +button.dataset.region, alignH: button.dataset.alignH });
      sendOp({ type: 'setAlignV', region: +button.dataset.region, alignV: button.dataset.alignV });
    };
  });

  // Settings commit on change only (blur or Enter for text and number);
  // editing a field again clears its inline error first.
  document.querySelectorAll('.settings-form [data-setting-key]').forEach(el => {
    const region = +el.dataset.settingRegion;
    const key = el.dataset.settingKey;
    el.addEventListener('input', () => clearSettingError(region, key));
    el.onchange = () => commitSetting(el, region, key);
  });

  const addOpen = document.getElementById('addWidgetOpen');
  if (addOpen) addOpen.onclick = () => (browserOpen ? closeBrowser() : openBrowser());
  if (browserOpen) wireBrowser();

  document.querySelectorAll('[data-scope]').forEach(button => {
    button.onclick = () => {
      inspectorScope = button.dataset.scope;
      render();
    };
  });
  const replace = document.querySelector('[data-replace-region]');
  if (replace) replace.onclick = () => openBrowser(+replace.dataset.replaceRegion);
  ensureSources();
  ensureSourcesSpace();

  wireCanvasInteraction();
}

// The canvas hit targets, drop zones and their drag/click handlers. Its own
// function so a mode switch can rebuild the editor targets without rebuilding
// the rest of the shell (a settings field must survive a view switch).
function wireCanvasInteraction() {
  const interaction = document.getElementById('canvasInteraction');
  if (!interaction || mode === 'live') return;
  interaction.ondragover = event => {
    event.preventDefault();
    event.dataTransfer.dropEffect = Array.from(event.dataTransfer.types).includes('text/slot') ? 'move' : 'copy';
    interaction.classList.add('dragging');
    showDropTarget(dropTargetForEvent(event));
  };
  interaction.ondragleave = event => {
    if (!interaction.contains(event.relatedTarget)) {
      interaction.classList.remove('dragging');
      showDropTarget('');
    }
  };
  interaction.ondrop = event => {
    event.preventDefault();
    const target = dropTargetForEvent(event);
    const widget = event.dataTransfer.getData('text/widget');
    const source = event.dataTransfer.getData('text/slot');
    if (source !== '') {
      sendOp({ type: 'moveWidget', source: +source, target });
    } else if (widget) {
      sendOp({ type: 'dropWidget', widget, target });
      finishPlacement(target);
    }
    dragDropHandled = true;
    interaction.classList.remove('dragging');
    document.querySelector('.console')?.classList.remove('is-dragging');
    showDropTarget('');
  };

  interaction.querySelectorAll('.canvas-widget-hit').forEach(hit => {
    // Clicking an occupied half selects it for the tune rail (U22); dragging
    // keeps the move/remove semantics below.
    hit.onclick = () => {
      selectedRegion = +hit.dataset.slot;
      inspectorScope = 'region';
      const wasOpen = browserOpen;
      if (browserOpen) { browserOpen = false; browserTarget = null; placingWidget = null; browserQuery = ''; }
      render();
      if (wasOpen && !drawerBeforeBrowser) setInspectorOpen(false);
    };
    hit.ondragstart = event => {
      dragDropHandled = false;
      event.dataTransfer.setData('text/slot', hit.dataset.slot);
      event.dataTransfer.effectAllowed = 'move';
      interaction.classList.add('dragging');
    };
    hit.ondragend = () => {
      interaction.classList.remove('dragging');
      showDropTarget('');
      if (!dragDropHandled) sendOp({ type: 'removeWidget', region: +hit.dataset.slot });
    };
  });
}

function wireControls() {
  const debugSwitch = document.getElementById('debugSwitch');
  if (debugSwitch) debugSwitch.onchange = () => setDebugMode(debugSwitch.checked);
  if (variant === 'A') wireConsoleControls();
  else wireWorkbenchControls();
}

document.querySelectorAll('#variant-switch [data-variant]').forEach(b => {
  b.onclick = () => {
    variant = b.dataset.variant;
    const url = new URL(location.href);
    if (variant === 'A') {
      url.searchParams.delete('variant');
    } else {
      url.searchParams.set('variant', 'workbench');
    }
    history.replaceState(null, '', url);
    render();
  };
});

// Scene-slot keys (1A): digits jump, [ and ] cycle. Console-only for v1.
// Registered once at the top level: render() rebuilds the DOM, and a
// listener inside it would stack on every websocket message. Selection is
// editor-only (S05a): a digit never changes the panel.
document.addEventListener('keydown', (event) => {
  if (variant !== 'A' || !scene) return;
  const editingField = event.target && ['INPUT', 'SELECT', 'TEXTAREA'].includes(event.target.tagName);
  if (event.key === 'Escape') {
    // Search owns its own staged Escape behavior. Other form controls only
    // close the narrow Inspector; outside it, keep their native behavior.
    if (editingField) {
      if (!inspectorDrawer()?.contains(event.target) || browserOpen) return;
      const field = event.target;
      if ((field.tagName === 'INPUT' && !['checkbox', 'radio', 'file'].includes(field.type)) || field.tagName === 'TEXTAREA') {
        const onChange = field.onchange;
        field.onchange = null;
        field.value = field.defaultValue;
        field.blur();
        field.onchange = onChange;
      }
    }
    event.preventDefault();
    if (whyDrawerOpen) {
      closeWhy();
    } else if (pendingSceneSlot) {
      pendingSceneSlot = null;
      render();
    } else if (browserOpen && placingWidget && !settingsOpen && !advancedOpen) {
      const widget = placingWidget;
      placingWidget = null;
      patchBrowser(`.palette-card[data-widget="${CSS.escape(widget)}"]`);
    } else if (settingsOpen || advancedOpen || placingWidget) {
      settingsOpen = false;
      advancedOpen = false;
      placingWidget = null;
      render();
    } else if (browserOpen) {
      closeBrowser();
    } else if (inspectorOpen) {
      setInspectorOpen(false);
      document.getElementById('inspectorToggle')?.focus();
    }
    return;
  }
  if (editingField) return;
  const digit = ['1', '2', '3', '4'].indexOf(event.key);
  if (digit >= 0) {
    requestSceneSlot(digit + 1);
  } else if (event.key === ']') {
    requestSceneSlot(selectedSlot() % 4 + 1);
  } else if (event.key === '[') {
    requestSceneSlot((selectedSlot() + 2) % 4 + 1);
  }
});

// U22 popover dismissal: a click outside the open popover, pocket, or
// placement menu closes them. Registered once; render() rebuilds the DOM.
document.addEventListener('click', (event) => {
  if (variant !== 'A') return;
  const el = event.target;
  if (el && el.closest && el.closest('.settings-popover, #settingsGear, .advanced-pocket, .placement-popover, .palette-card, .widget-browser, #addWidgetOpen')) return;
  if (settingsOpen || advancedOpen || placingWidget) {
    settingsOpen = false;
    advancedOpen = false;
    placingWidget = null;
    render();
  }
});
