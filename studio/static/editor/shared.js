// shared.js: Widget lists and labels, the scene state every area reads, small helpers.
// Shared scope with the other editor files; see README.md.

const WIDGET_KINDS = ['clock', 'weather', 'ai_usage', 'sessions', 'push_data', 'system_health', 'timer', 'news', 'sports_scores', 'photo', 'video', 'video_stream', 'plugin'];
const SIZE_MODES = ['contain', 'cover', 'stretch', 'actual'];
// Consumer names (U22): what the owner calls each widget. Deliberately not
// the server's WIDGET_SPECS labels for three renamed kinds; the spec labels
// stay server-side.
const WIDGET_LABELS = {
  clock: 'Clock', weather: 'Weather', ai_usage: 'AI usage', sessions: 'Sessions', push_data: 'My data', system_health: 'System health', timer: 'Timer', news: 'News', sports_scores: 'Scores',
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
