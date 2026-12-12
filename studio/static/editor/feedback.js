// feedback.js: mark up the preview and save it to the feedback inbox.
// The modal is built on first use and appended to <body>, so an editor
// re-render never removes an open markup. Save posts one PNG plus an
// optional note; the server writes it under the application data
// directory's feedback/ folder (docs/design/studio-markup.md).

let markupOpen = false;
let markupTool = 'pen';
let markupShapes = [];
let markupCurrent = null;

const MARKUP_COLOR = '#ff5a5f';
const MARKUP_WIDTH = 4;

function markupModal() {
  let modal = document.getElementById('ocMarkupModal');
  if (modal) return modal;
  modal = document.createElement('div');
  modal.id = 'ocMarkupModal';
  modal.className = 'oc-markup-modal';
  modal.hidden = true;
  modal.innerHTML = `
    <div class="oc-markup-panel" role="dialog" aria-modal="true" aria-label="Mark up the preview">
      <div class="oc-markup-tools" role="toolbar" aria-label="Markup tools">
        <button type="button" data-markup-tool="pen" aria-pressed="true">Pen</button>
        <button type="button" data-markup-tool="circle" aria-pressed="false">Circle</button>
        <button type="button" data-markup-tool="arrow" aria-pressed="false">Arrow</button>
        <button type="button" data-markup-undo>Undo</button>
        <button type="button" data-markup-clear>Clear</button>
        <label class="oc-markup-note">Note <input data-markup-note maxlength="500" placeholder="Optional"></label>
        <span class="oc-markup-status" data-markup-status role="status"></span>
        <button type="button" class="oc-markup-save" data-markup-save>Save</button>
        <button type="button" data-markup-close>Close</button>
      </div>
      <div class="oc-markup-stage">
        <img data-markup-image alt="Preview to mark up">
        <canvas data-markup-canvas aria-label="Annotation layer"></canvas>
      </div>
    </div>`;
  document.body.appendChild(modal);
  wireMarkup(modal);
  return modal;
}

function markupStatus(modal, text) {
  const status = modal.querySelector('[data-markup-status]');
  if (status) status.textContent = text;
}

function openMarkup() {
  const preview = document.getElementById('preview');
  if (!preview || preview.hidden || !preview.src) return;
  const modal = markupModal();
  const image = modal.querySelector('[data-markup-image]');
  image.src = preview.src;
  markupShapes = [];
  markupCurrent = null;
  markupTool = 'pen';
  modal.querySelectorAll('[data-markup-tool]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.markupTool === 'pen'));
  });
  modal.querySelector('[data-markup-note]').value = '';
  markupStatus(modal, '');
  modal.hidden = false;
  markupOpen = true;
  if (image.complete && image.naturalWidth) sizeMarkupCanvas(modal);
  else image.onload = () => sizeMarkupCanvas(modal);
}

function closeMarkup() {
  const modal = document.getElementById('ocMarkupModal');
  if (!modal) return;
  modal.hidden = true;
  markupOpen = false;
  markupShapes = [];
  markupCurrent = null;
}

function sizeMarkupCanvas(modal) {
  const image = modal.querySelector('[data-markup-image]');
  const canvas = modal.querySelector('[data-markup-canvas]');
  const rect = image.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  canvas.width = Math.round(rect.width);
  canvas.height = Math.round(rect.height);
  redrawMarkup(canvas);
}

function markupPoint(canvas, event) {
  const rect = canvas.getBoundingClientRect();
  return [
    (event.clientX - rect.left) * canvas.width / rect.width,
    (event.clientY - rect.top) * canvas.height / rect.height,
  ];
}

function drawMarkupShape(context, shape) {
  context.beginPath();
  if (shape.tool === 'pen') {
    shape.points.forEach((point, index) => {
      if (index === 0) context.moveTo(point[0], point[1]);
      else context.lineTo(point[0], point[1]);
    });
    context.stroke();
    return;
  }
  if (shape.tool === 'circle') {
    const [x1, y1] = shape.start;
    const [x2, y2] = shape.end;
    context.ellipse((x1 + x2) / 2, (y1 + y2) / 2, Math.abs(x2 - x1) / 2, Math.abs(y2 - y1) / 2, 0, 0, Math.PI * 2);
    context.stroke();
    return;
  }
  const [x1, y1] = shape.start;
  const [x2, y2] = shape.end;
  const angle = Math.atan2(y2 - y1, x2 - x1);
  const head = Math.max(10, Math.min(24, Math.hypot(x2 - x1, y2 - y1) * 0.25));
  context.moveTo(x1, y1);
  context.lineTo(x2, y2);
  context.moveTo(x2, y2);
  context.lineTo(x2 - head * Math.cos(angle - Math.PI / 6), y2 - head * Math.sin(angle - Math.PI / 6));
  context.moveTo(x2, y2);
  context.lineTo(x2 - head * Math.cos(angle + Math.PI / 6), y2 - head * Math.sin(angle + Math.PI / 6));
  context.stroke();
}

function redrawMarkup(canvas) {
  const context = canvas.getContext('2d');
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.strokeStyle = MARKUP_COLOR;
  context.lineWidth = MARKUP_WIDTH;
  context.lineCap = 'round';
  context.lineJoin = 'round';
  markupShapes.forEach(shape => drawMarkupShape(context, shape));
  if (markupCurrent) drawMarkupShape(context, markupCurrent);
}

function wireMarkup(modal) {
  const canvas = modal.querySelector('[data-markup-canvas]');
  modal.querySelectorAll('[data-markup-tool]').forEach(button => {
    button.onclick = () => {
      markupTool = button.dataset.markupTool;
      modal.querySelectorAll('[data-markup-tool]').forEach(other => {
        other.setAttribute('aria-pressed', String(other === button));
      });
    };
  });
  modal.querySelector('[data-markup-undo]').onclick = () => {
    markupShapes.pop();
    redrawMarkup(canvas);
  };
  modal.querySelector('[data-markup-clear]').onclick = () => {
    markupShapes = [];
    markupCurrent = null;
    redrawMarkup(canvas);
  };
  modal.querySelector('[data-markup-close]').onclick = closeMarkup;
  modal.querySelector('[data-markup-save]').onclick = () => saveMarkup(modal);

  canvas.addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    canvas.setPointerCapture(event.pointerId);
    const point = markupPoint(canvas, event);
    markupCurrent = markupTool === 'pen'
      ? { tool: 'pen', points: [point] }
      : { tool: markupTool, start: point, end: point };
    redrawMarkup(canvas);
  });
  canvas.addEventListener('pointermove', event => {
    if (!markupCurrent) return;
    const point = markupPoint(canvas, event);
    if (markupCurrent.tool === 'pen') markupCurrent.points.push(point);
    else markupCurrent.end = point;
    redrawMarkup(canvas);
  });
  const finish = () => {
    if (!markupCurrent) return;
    if (markupCurrent.tool === 'pen' && markupCurrent.points.length < 2) {
      markupCurrent.points.push(markupCurrent.points[0]);
    }
    markupShapes.push(markupCurrent);
    markupCurrent = null;
    redrawMarkup(canvas);
  };
  canvas.addEventListener('pointerup', finish);
  canvas.addEventListener('pointercancel', finish);
}

async function saveMarkup(modal) {
  const image = modal.querySelector('[data-markup-image]');
  const canvas = modal.querySelector('[data-markup-canvas]');
  if (!image.naturalWidth) {
    markupStatus(modal, 'Preview is not ready');
    return;
  }
  const composite = document.createElement('canvas');
  composite.width = image.naturalWidth;
  composite.height = image.naturalHeight;
  const context = composite.getContext('2d');
  context.drawImage(image, 0, 0);
  context.drawImage(canvas, 0, 0, composite.width, composite.height);
  const note = modal.querySelector('[data-markup-note]').value;
  markupStatus(modal, 'Saving…');
  try {
    const response = await fetch('/feedback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image: composite.toDataURL('image/png'), note }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || `status ${response.status}`);
    markupStatus(modal, `Saved ${payload.saved}`);
  } catch (error) {
    markupStatus(modal, `Save failed: ${error.message}`);
  }
}

document.addEventListener('click', event => {
  const button = event.target instanceof Element ? event.target.closest('[data-oc-markup]') : null;
  if (!button) return;
  event.preventDefault();
  openMarkup();
});

document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && markupOpen) closeMarkup();
});

window.addEventListener('resize', () => {
  const modal = document.getElementById('ocMarkupModal');
  if (markupOpen && modal) sizeMarkupCanvas(modal);
});
