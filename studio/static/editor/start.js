// start.js: Runs last: opens the websocket and loads widget specs once every file is defined.
// Shared scope with the other editor files; see README.md.

connectWs();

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
