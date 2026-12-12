// normal-actions.js: Normal editor's actions and event handlers (choose, place, layout, drag) and wiring.
// Shared scope with the other editor files; see README.md.

function normalOpenChooser(target = null) {
  const open = () => {
    normalReturnFocusEl = document.activeElement;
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

// One setting change from a button, switch or picture card. The reply shows
// the "Saved" note next to the control (handleNormalReply).
function normalSettingButton(el, key, value) {
  const region = normalSelectedIndex();
  if (region === null) return;
  normalCommit({ type: 'setWidgetSetting', region, key, value },
    { setting: { region, key, el, widget: scene.regions[region]?.widget } });
}

function normalChoiceClick(el) {
  const raw = el.dataset.value;
  const type = el.dataset.type;
  const value = type === 'number' ? Number(raw) : type === 'boolean' ? raw === 'true' : raw;
  normalSettingButton(el, el.dataset.settingKey, value);
}

function normalMetricToggle(el) {
  const region = normalSelectedIndex();
  if (region === null) return;
  // Quick successive clicks build on the value just sent, not the older scene.
  const base = normalMetricsSent && normalMetricsSent.region === region ? normalMetricsSent.value : normalFieldValue(region, 'metrics');
  const chosen = new Set(String(base).split(',').map(part => part.trim()).filter(Boolean));
  if (chosen.has(el.dataset.ocMetric)) {
    if (chosen.size === 1) return;   // at least one tile stays on
    chosen.delete(el.dataset.ocMetric);
  } else chosen.add(el.dataset.ocMetric);
  const value = NORMAL_SYSTEM_METRICS.map(item => item[0]).filter(key => chosen.has(key)).join(',');
  normalMetricsSent = { region, value };
  normalSettingButton(el, 'metrics', value);
}

// Change / Set your location opens the existing Sources location setup.
function normalOpenWeatherSetup() {
  sourceSettingsAt = 0;
  setSpace('sources');
  setDebugMode(true, false);
  let tries = 0;
  const reveal = () => {
    const input = document.getElementById('weatherPlaceSearch');
    if (input) { input.scrollIntoView({ block: 'center' }); input.focus(); return; }
    if (++tries < 20) setTimeout(reveal, 150);
  };
  setTimeout(reveal, 150);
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
  if (field === 'fallback') normalCommit({ type: 'setRegionFallback', region, value }, { saved: 'fallback' });
}

function normalTimerAction(action) {
  const region = normalSelectedIndex();
  if (region === null) return;
  sendOp({ type: 'timerControl', region, action });
}

function normalFit(mode) {
  const region = normalSelectedIndex();
  if (region === null) return;
  normalCommit({ type: 'setSizeMode', region, sizeMode: mode }, { saved: 'sizeMode' });
}

function normalClick(event) {
  document.querySelectorAll('.oc-menu[open]').forEach(menu => { if (!menu.contains(event.target)) menu.open = false; });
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
  if (target.id === 'ocUndo') { normalUndo(); return; }
  if (target.dataset.ocNewScene !== undefined) { const slot = normalNewSceneSlot(); if (slot) normalActivateScene(slot); return; }
  if (target.dataset.ocSpace) {
    setSpace(target.dataset.ocSpace);
    setDebugMode(true, false);
    return;
  }
  if (target.id === 'ocStopVideo') { sendOp({ type: 'stopVideo' }); return; }
  if (target.dataset.ocReplace !== undefined) {
    normalOpenChooser(scene.layout === 'full' ? 'center' : target.dataset.ocReplace === '0' ? 'left' : 'right'); return;
  }
  if (target.dataset.ocPhotoIndex !== undefined) {
    normalCommit({ type: 'setPhotoIndex', region: normalSelectedIndex(), photoIndex: Number(target.dataset.ocPhotoIndex) }, { saved: 'photoIndex' }); return;
  }
  if (target.dataset.ocRemove !== undefined) { normalRemove(); return; }
  if (target.dataset.ocCard !== undefined) { normalSettingButton(target, target.dataset.cardKey, target.dataset.cardValue); return; }
  if (target.dataset.ocChoice !== undefined) { normalChoiceClick(target); return; }
  if (target.dataset.ocSwitch !== undefined) { normalSettingButton(target, target.dataset.settingKey, target.getAttribute('aria-checked') !== 'true'); return; }
  if (target.dataset.ocMetric) { normalMetricToggle(target); return; }
  if (target.dataset.ocWeatherLocation !== undefined) { normalOpenWeatherSetup(); return; }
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
    if (!source || editsPaused() || normalPanel) {
      event.preventDefault();
      return;
    }
    const widget = source.dataset.ocShelfKind;
    drag = { widget, region: Number(source.dataset.ocRegion), revision: normalRevision };
    event.dataTransfer.setData('text/plain', widget || 'Studio widget');
    event.dataTransfer.effectAllowed = widget ? 'copy' : 'move';
  });
  canvas.addEventListener('dragover', event => {
    if (!drag || editsPaused() || drag.revision !== normalRevision) { clear(); return; }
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
    if (!drag || editsPaused() || drag.revision !== normalRevision) return;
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
  wireNormalDrag(root);
  patchNormalThumbs();
}
