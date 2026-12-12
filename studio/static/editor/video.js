// video.js: Video picker, FFmpeg readiness, staging and Play/Stop controls.
// Shared scope with the other editor files; see README.md.

// The picker's current staging record: { media_id, filename }. Never a path.
let staged = null;
let videoDecoder = { ready: null, message: 'Check FFmpeg before selecting a clip.' };
let videoDecoderCheckPending = false;
let videoSelectionPending = false;
let videoRequestController = null;
// U22: the tune rail's media fields, consumer labels - no fps text, no
// resolution metadata.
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
