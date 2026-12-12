// normal-commits.js: Normal editor's op queue, commits, Undo, replies, retry and setting edits.
// Shared scope with the other editor files; see README.md.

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
  if (editsPaused() || !ws || ws.readyState !== WebSocket.OPEN) {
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
  if (editsPaused() || !ws || ws.readyState !== WebSocket.OPEN) {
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
    normalMetricsSent = null;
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
  const savedKey = inFlight.meta && (inFlight.meta.setting ? inFlight.meta.setting.key : inFlight.meta.saved);
  if (savedKey) normalFlashSaved(savedKey);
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
  if (!ok) return editsPaused() ? 'offline' : 'invalid';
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
