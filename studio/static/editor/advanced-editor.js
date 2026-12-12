// advanced-editor.js: Advanced (Console) shell, render(), inspector drawer, canvas drag/drop, wiring and keyboard.
// Shared scope with the other editor files; see README.md.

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
  if (activeSpace !== 'studio' || !inspectorOpen || !inspectorNarrow.matches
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
  // U22: the F Showcase 2 shell - a 54 px toolbar (brand, the
  // layout control, connection pill, settings gear), then a main grid of the
  // canvas column (panel card + under-strip, widget strip below) and the
  // 332 px tune rail. No other top-level zones.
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

function render() {
  if (!scene) return;
  document.body.dataset.ui = debugMode ? 'debug' : 'normal';
  const normalCss = document.getElementById('normal-css');
  const consoleCss = document.getElementById('console-css');
  if (normalCss) normalCss.disabled = debugMode;
  if (consoleCss) consoleCss.disabled = !debugMode;
  if (!debugMode) {
    renderNormal();
    return;
  }
  syncThumbnails();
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
  wireConsoleControls();
}

// Scene-slot keys (1A): digits jump, [ and ] cycle.
// Registered once at the top level: render() rebuilds the DOM, and a
// listener inside it would stack on every websocket message. Selection is
// editor-only (S05a): a digit never changes the panel.
document.addEventListener('keydown', (event) => {
  if (!scene) return;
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
  const el = event.target;
  if (el && el.closest && el.closest('.settings-popover, #settingsGear, .advanced-pocket, .placement-popover, .palette-card, .widget-browser, #addWidgetOpen')) return;
  if (settingsOpen || advancedOpen || placingWidget) {
    settingsOpen = false;
    advancedOpen = false;
    placingWidget = null;
    render();
  }
});
