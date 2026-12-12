// widget-browser.js: Advanced editor's Add widget browser and placement choices.
// Shared scope with the other editor files; see README.md.

function widgetPreviewHTML(widget) {
  const preview = {
    clock: '<div class="thumb-clock">12:48</div>',
    weather: '<div class="thumb-weather"><b>72°</b><small>Partly cloudy</small></div>',
    ai_usage: '<div class="thumb-usage"><b>42%</b><small>AI usage</small><span></span></div>',
    photo: '<div class="thumb-photo"></div>',
    video: '<div class="thumb-video">▶</div>',
  };
  return preview[widget] || `<div class="thumb-generic">${escapeHTML(labelFor(widget))}</div>`;
}

// --- S06: Add Widget browser ----------------------------------------------
// One catalog entry per available built-in or template kind, searchable
// by name and purpose. The two unavailable media kinds are kept for saved scenes. Placement
// keeps the existing dropWidget op and its three targets; only the words
// change, so each choice says what it will do to the composition.

function widgetCatalog() {
  const available = allKinds().filter(kind => kind !== 'video_stream' && kind !== 'plugin');
  return available.map(kind => {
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
    <span class="strip-hint">${widgetCatalog().length} widgets &middot; search by name or purpose</span>`;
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
