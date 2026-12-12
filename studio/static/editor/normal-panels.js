// normal-panels.js: Normal editor's generic panel, setting fields, chooser, keep-half prompt and banner markup.
// Shared scope with the other editor files; see README.md.

function normalGenericPanel(index, region, spec) {
  const fields = spec ? spec.settings : [];
  const info = WIDGET_INFO[region.widget];
  const body = fields.length ? fields.map(field => normalSettingsField(index, field.key)).join('') : `<p class="oc-note">${escapeHTML(info && info.needs ? info.needs : 'This widget has no adjustable settings.')}</p>`;
  return `<div class="oc-fields">
    ${body}
    ${fields.length && info && info.needs ? `<p class="oc-note oc-wide">Setup: ${escapeHTML(info.needs)}</p>` : ''}
    ${normalFallbackHTML(index, region)}
  </div>`;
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
  const id = `oc-setting-${index}-${field.key}`;
  const error = normalFieldErrors.get(`${index}:${key}`);
  return `<div class="oc-field">
    <label for="${escapeHTML(id)}" class="oc-field-label"><span>${escapeHTML(field.label)}</span><span class="oc-saved" data-oc-saved-for="${escapeHTML(key)}" role="status" hidden>Saved</span></label>
    ${normalControlHTML(index, field, value)}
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

const NORMAL_FALLBACK_KINDS = ['weather', 'news', 'sports_scores', 'ai_usage', 'sessions'];

function normalFallbackHTML(index, region) {
  if (!NORMAL_FALLBACK_KINDS.includes(region.widget)) return '';
  return `<div class="oc-field oc-wide"><label for="oc-fallback-${index}">If unavailable, show</label>
    <select id="oc-fallback-${index}" data-oc-region-field="fallback" data-setting-region="${index}">
      <option value="" ${region.fallback ? '' : 'selected'}>None</option>
      ${FALLBACK_CAPABLE.map(kind => `<option value="${kind}" ${region.fallback === kind ? 'selected' : ''}>${escapeHTML(labelFor(kind))}</option>`).join('')}
    </select>
  </div>`;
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
  return target === 'left' ? 'Left half' : 'Right half';
}

function normalPlacementTargets(fromShelf = false) {
  if (normalChooserTarget !== null) return [normalChooserTarget];
  if (!fromShelf) return ['left', 'center', 'right'];
  if (scene.layout !== 'split') return ['center'];
  return [normalSelectedIndex() === 1 ? 'right' : 'left'];
}

function normalLayoutHTML() {
  return `<div class="oc-popover" role="dialog" aria-label="Keep a region">
    <div>
      <h3>Keep which half?</h3>
      <div class="oc-popover-row" role="group" aria-label="Keep a region">
        <button type="button" data-oc-keep="left">Keep left</button>
        <button type="button" data-oc-keep="right">Keep right</button>
        <button type="button" data-oc-cancel-keep>Cancel</button>
      </div>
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
