/* Burton Pin Editor -- Leaflet map + edit routing UI.
 * Pins are color-coded by source (curated vs auto-discovered). Edits accumulate in a
 * pending tray and only hit disk on Save; the id prefix decides the source file
 * server-side (see edits.py). */
'use strict';

const FIELDS = ['name', 'category', 'address', 'phone', 'website', 'hours'];
const OPT_FIELDS = ['address', 'phone', 'website', 'hours'];

const state = {
  byId: {},          // id -> working feature (geometry + properties kept live)
  orig: {},          // id -> {coords:[lng,lat], props:{...}} snapshot for undo/no-op
  markers: {},       // id -> L.marker
  categories: [],
  bbox: null,        // [minLng, minLat, maxLng, maxLat]
  pending: [],       // edit ops (the tray)
  mode: 'select',
  selectedId: null,
  addSeq: 0,
  lastSummary: '',
  busy: false,
  regenerationPending: false, // source files saved, generated dataset not yet confirmed
  saveUnknown: false,         // a lost save response must never be blindly replayed
};

let map, boundaryLayer;

const $ = (id) => document.getElementById(id);
const isAdd = (id) => String(id).startsWith('new:');
const isCurated = (id) => /^(burton:|manual:|new:)/.test(String(id));

function toast(msg, kind) {
  const t = $('toast');
  t.textContent = msg;
  t.className = 'toast' + (kind ? ' ' + kind : '');
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, 3200);
}

async function getJSON(url) { return (await fetch(url)).json(); }
async function postJSON(url, body) {
  const r = await fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  // A server error can arrive after a partial source-file write or Git action.
  // Treat that outcome like a lost response, never as a safe-to-repeat rejection.
  if (r.status >= 500) throw new Error(`Server error (${r.status})`);
  const data = await r.json();
  return r.ok ? data : { ok: false, error: data.error || `Request rejected (${r.status})` };
}

/* ---- markers ---------------------------------------------------------- */

function pinClass(id) {
  let cls = isCurated(id) ? 'curated' : 'discovered';
  if (hasOp(id, 'delete')) cls += ' deleted';
  else if (hasOp(id, 'move') || hasOp(id, 'edit') || isAdd(id)) cls += ' edited';
  if (id === state.selectedId) cls += ' selected';
  return cls;
}

function icon(id) {
  return L.divIcon({
    className: '', html: `<div class="pin ${pinClass(id)}"></div>`,
    iconSize: [12, 12], iconAnchor: [6, 6],
  });
}

function refreshMarker(id) {
  const m = state.markers[id];
  if (m) m.setIcon(icon(id));
}

function addMarker(feature) {
  const [lng, lat] = feature.geometry.coordinates;
  const m = L.marker([lat, lng], {
    draggable: true, icon: icon(feature.id),
    title: feature.properties.name || feature.id,
  });
  m.on('click', () => selectPin(feature.id));
  m.on('dragend', () => onDragEnd(feature.id));
  m.addTo(map);
  state.markers[feature.id] = m;
}

function onDragEnd(id) {
  const m = state.markers[id];
  if (state.busy || state.saveUnknown || hasOp(id, 'delete')) {
    const [lng, lat] = state.byId[id].geometry.coordinates;
    m.setLatLng([lat, lng]);
    return;
  }
  const ll = m.getLatLng();
  recordMove(id, [ll.lng, ll.lat]);
}

/* ---- pending edits ---------------------------------------------------- */

function hasOp(id, op) { return state.pending.some((e) => e.id === id && e.op === op); }
function dropOps(id, op) {
  state.pending = state.pending.filter((e) => !(e.id === id && (op ? e.op === op : true)));
}

function recordMove(id, coords) {
  if (state.busy || state.saveUnknown) return;
  state.byId[id].geometry.coordinates = coords;
  if (isAdd(id)) {
    const a = state.pending.find((e) => e.op === 'add' && e.id === id);
    if (a) a.coordinates = coords;
  } else {
    dropOps(id, 'move');
    const o = state.orig[id].coords;
    const moved = Math.abs(o[0] - coords[0]) > 1e-7 || Math.abs(o[1] - coords[1]) > 1e-7;
    if (moved) state.pending.push({ op: 'move', id, coordinates: coords });
  }
  afterChange(id);
  bboxHint(coords);
}

function fieldEqual(a, b) {
  if (Array.isArray(a) || Array.isArray(b)) return JSON.stringify(a ?? []) === JSON.stringify(b ?? []);
  return (a || '') === (b || '');
}

// Merge partial field changes into an existing pin, recompute the minimal edit op vs
// the original, and update the tray/marker. Shared by the panel and Excel import.
function recordFieldEdit(id, partial) {
  if (state.busy || state.saveUnknown) return;
  const f = state.byId[id];
  if (!f) return;
  const orig = state.orig[id].props || {};
  f.properties = { ...f.properties, ...partial };
  const changed = {};
  FIELDS.forEach((k) => {
    const nv = f.properties[k] ?? '';
    if (!fieldEqual(nv, orig[k])) changed[k] = nv;
  });
  dropOps(id, 'edit');
  if (Object.keys(changed).length) state.pending.push({ op: 'edit', id, fields: changed });
  if (state.markers[id]) state.markers[id].options.title = f.properties.name || id;
  afterChange(id);
}

function applyFields() {
  if (state.busy || state.saveUnknown) return;
  const id = state.selectedId;
  if (!id) return;
  const vals = {};
  FIELDS.forEach((k) => { vals[k] = $('f-' + k).value.trim(); });
  if (!vals.name || !vals.category) { toast('Name and category are required', 'err'); return; }

  const curCat = state.byId[id]?.properties?.category;
  if (Array.isArray(curCat) && curCat.length > 0 && vals.category === curCat[0]) {
    vals.category = curCat.slice();
  }

  if (isAdd(id)) {
    const f = state.byId[id];
    const a = state.pending.find((e) => e.op === 'add' && e.id === id);
    a.name = vals.name; a.category = vals.category; a.fields = {};
    OPT_FIELDS.forEach((k) => { if (vals[k]) a.fields[k] = vals[k]; });
    f.properties = { ...f.properties, ...vals };
    state.markers[id].options.title = vals.name;
    afterChange(id);
  } else {
    recordFieldEdit(id, vals);
  }
  toast('Applied to pending changes', 'ok');
}

function recordDelete(id) {
  if (state.busy || state.saveUnknown) return;
  if (isAdd(id)) { removeAdd(id); return; }
  dropOps(id);                          // clear any move/edit on this pin
  state.pending.push({ op: 'delete', id });
  afterChange(id);
}

function deletePin() {
  const id = state.selectedId;
  if (!id) return;
  recordDelete(id);
  closePanel();
}

function removeAdd(id) {
  dropOps(id);
  if (state.markers[id]) { map.removeLayer(state.markers[id]); delete state.markers[id]; }
  delete state.byId[id];
  closePanel();
  renderTray(); updateSaveBtn();
}

function undo(index) {
  if (state.busy || state.saveUnknown) return;
  const e = state.pending[index];
  if (!e) return;
  const id = e.id;
  if (e.op === 'add') { removeAdd(id); return; }
  state.pending.splice(index, 1);
  if (e.op === 'move') {
    state.byId[id].geometry.coordinates = state.orig[id].coords.slice();
    const [lng, lat] = state.orig[id].coords;
    if (state.markers[id]) state.markers[id].setLatLng([lat, lng]);
  } else if (e.op === 'edit') {
    state.byId[id].properties = { ...state.orig[id].props };
  }
  if (id === state.selectedId) openPanel(state.byId[id]);
  afterChange(id);
}

function afterChange(id) {
  refreshMarker(id);
  renderTray();
  updateSaveBtn();
}

/* ---- panel ------------------------------------------------------------ */

function selectPin(id) {
  const prev = state.selectedId;
  state.selectedId = id;
  if (prev && prev !== id) refreshMarker(prev);
  refreshMarker(id);
  openPanel(state.byId[id]);
}

function openPanel(feature) {
  const p = feature.properties || {};
  $('panel-title').textContent = isAdd(feature.id) ? 'New pin' : 'Edit pin';
  $('panel-id').textContent = feature.id + (isCurated(feature.id) ? '  (curated)' : '  (discovered)');
  FIELDS.forEach((k) => {
    if (k === 'category') return;
    $('f-' + k).value = p[k] || '';
  });
  const sel = $('f-category');
  const primaryCat = Array.isArray(p.category) ? p.category[0] : p.category;
  sel.value = primaryCat || state.categories[0];
  bboxHint(feature.geometry.coordinates);
  $('panel').hidden = false;
}

function closePanel() {
  const prev = state.selectedId;
  state.selectedId = null;
  $('panel').hidden = true;
  if (prev) refreshMarker(prev);
}

function bboxHint(coords) {
  const [lng, lat] = coords;
  const b = state.bbox;
  const out = b && (lng < b[0] || lng > b[2] || lat < b[1] || lat > b[3]);
  $('panel-hint').textContent = out ? 'Warning: this location is outside the city limits.' : '';
}

/* ---- tray ------------------------------------------------------------- */

function trayLabel(e) {
  const f = state.byId[e.id];
  const name = (f && f.properties.name) || e.name || e.id;
  if (e.op === 'add') return `Add "${e.name || '(unnamed)'}"`;
  if (e.op === 'move') return `Move ${name}`;
  if (e.op === 'edit') return `Edit ${name} (${Object.keys(e.fields).join(', ')})`;
  if (e.op === 'delete') return `Delete ${name}`;
  return e.op;
}

function renderTray() {
  const ul = $('tray');
  ul.innerHTML = '';
  state.pending.forEach((e, i) => {
    const li = document.createElement('li');

    const op = document.createElement('span');
    op.className = 'op ' + e.op;       // e.op is one of add/move/edit/delete
    op.textContent = e.op;

    const label = document.createElement('span');
    label.className = 'label';
    label.textContent = trayLabel(e);
    label.title = e.id || '';          // setting .title (not innerHTML) is safe

    const btn = document.createElement('button');
    btn.className = 'undo'; btn.type = 'button'; btn.textContent = 'undo';
    btn.disabled = state.busy || state.saveUnknown;
    btn.addEventListener('click', () => undo(i));

    li.append(op, label, btn);
    ul.appendChild(li);
  });
  $('tray-count').textContent = state.pending.length;
  $('discard-all').hidden = state.pending.length === 0;
}

function updateSaveBtn() {
  const locked = state.busy || state.saveUnknown;
  $('save').disabled = locked || (!state.pending.length && !state.regenerationPending);
  $('save').textContent = state.regenerationPending && !state.pending.length
    ? 'Retry regeneration' : 'Save & regenerate';
  for (const id of ['mode-add', 'import', 'reload', 'discard-all', 'apply-fields', 'delete-pin']) {
    $(id).disabled = locked;
  }
  const notice = $('save-state');
  notice.hidden = !state.regenerationPending && !state.saveUnknown;
  notice.textContent = state.saveUnknown
    ? 'The save result is unknown. Changes are still shown here. Check the source files on disk before restarting the editor; do not repeat the save without reconciling them.'
    : 'Source files are saved on disk. The map shows those saved changes, but regeneration is still required. Adjust pins if needed, or retry regeneration.';
  if (locked || state.pending.length || state.regenerationPending) $('publish').hidden = true;
}

function summarize() {
  const c = { add: 0, move: 0, edit: 0, delete: 0 };
  state.pending.forEach((e) => { c[e.op]++; });
  return Object.entries(c).filter(([, n]) => n > 0)
    .map(([op, n]) => `${n} ${op}`).join(', ');
}

/* ---- save / regenerate / publish -------------------------------------- */

async function save() {
  if (state.busy || state.saveUnknown || (!state.pending.length && !state.regenerationPending)) return;
  state.busy = true;
  renderTray(); updateSaveBtn();
  try {
    if (state.pending.length) {
      const summary = summarize();
      state.lastSummary = state.regenerationPending && state.lastSummary
        ? `${state.lastSummary}; ${summary}` : summary;
      toast('Saving source files...', 'ok');
      let saved;
      try {
        // Keep temporary ids in the request so the server can return the exact
        // assigned manual ids. A failed rebuild can then be repaired in place.
        saved = await postJSON('/api/save', { edits: state.pending });
      } catch {
        state.saveUnknown = true;
        showModal('Save result unknown', 'The response was lost. Source files may already contain these changes. Check the files on disk before restarting; this save will not be repeated automatically.', false);
        return;
      }
      if (!saved || typeof saved.ok !== 'boolean') {
        state.saveUnknown = true;
        showModal('Save result unknown', 'The server did not return a usable save receipt. Source files may already contain these changes. Check the files on disk before restarting; do not repeat this save without reconciling them.', false);
        return;
      }
      if (!saved.ok) {
        toast('Save failed: ' + (saved.error || ''), 'err');
        return;
      }
      const adds = state.pending.filter((e) => e.op === 'add');
      if (adds.some((e) => !saved.addIds || !saved.addIds[e.id])) {
        state.saveUnknown = true;
        showModal('Saved; pin ids unavailable', 'Source files were saved, but the assigned new-pin ids were not returned. Check the saved source files before restarting. Repeating this save could add duplicates.', false);
        return;
      }
      const deleted = new Set(state.pending.filter((e) => e.op === 'delete').map((e) => e.id));
      const features = Object.values(state.byId).filter((f) => !deleted.has(f.id)).map((f) => ({
        ...f, id: (saved.addIds || {})[f.id] || f.id,
      }));
      state.pending = [];
      state.regenerationPending = true;
      replaceFeatures(features);
    }

    toast('Regenerating data.geojson...', 'ok');
    let reg;
    try {
      reg = await postJSON('/api/regenerate', {});
    } catch {
      showModal('Sources saved; regeneration unconfirmed', 'Source files were saved. The rebuild response was lost. Your saved changes remain on the map; use Retry regeneration without saving them again.', false);
      return;
    }
    if (!reg.ok) {
      showModal('Sources saved; regeneration failed', `Source files were saved, but the generated dataset was not updated. Adjust the saved pins if needed, or retry regeneration. Nothing will be published.\n\nPIPELINE FAILED (exit ${reg.returncode})\n${reg.stderr || reg.stdout || ''}`, false);
      return;
    }
    state.regenerationPending = false;
    let diff = 'Diff unavailable.';
    try { diff = (await getJSON('/api/diff')).diff; } catch { /* rebuilding succeeded */ }
    let reloadNote = '';
    try { await reload(); } catch { reloadNote = '\n\nThe refreshed map could not be loaded. Your saved changes remain visible; use Reload to try again.'; }
    showModal('Saved + regenerated', `Pipeline OK. Features: ${reg.before} -> ${reg.after}\n\n${diff}${reloadNote}`, true);
  } finally {
    state.busy = false;
    renderTray(); updateSaveBtn();
  }
}

function showModal(title, body, canPublish) {
  $('modal-title').textContent = title;
  $('modal-body').textContent = body;
  $('publish').hidden = !canPublish;
  $('modal').hidden = false;
}
function closeModal() { $('modal').hidden = true; }

async function publish() {
  $('publish').disabled = true;
  try {
    const r = await postJSON('/api/publish', { summary: state.lastSummary });
    if (r.ok) { toast('Published: committed + pushed', 'ok'); closeModal(); }
    else if (r.committed) toast('Committed but push failed: ' + r.detail, 'err');
    else toast(`Publish failed (${r.step}): ${r.detail || r.error || ''}`, 'err');
  } catch {
    toast('Publish result unconfirmed. Check Git branch/upstream status before retrying; the request was not repeated automatically.', 'err');
  } finally {
    $('publish').disabled = false;
  }
}

/* ---- load / reload ---------------------------------------------------- */

async function reload() {
  // Fetch first. A failed reload must not destroy the current working map/tray.
  const data = await getJSON('/api/data');
  if (!data || !Array.isArray(data.features) || !Array.isArray(data.categories)) {
    throw new Error('Invalid pin data');
  }
  state.categories = data.categories;
  state.bbox = data.bbox;
  state.pending = [];
  fillCategorySelect();
  replaceFeatures(data.features);
}

function replaceFeatures(features) {
  Object.values(state.markers).forEach((m) => map.removeLayer(m));
  state.markers = {}; state.byId = {}; state.orig = {};
  state.selectedId = null; $('panel').hidden = true;
  features.forEach((f) => {
    if (!f.geometry || !f.geometry.coordinates) return;
    state.byId[f.id] = f;
    state.orig[f.id] = {
      coords: f.geometry.coordinates.slice(),
      props: { ...f.properties },
    };
    addMarker(f);
  });
  $('count').textContent = `${Object.keys(state.byId).length} pins`;
  renderTray(); updateSaveBtn();
}

async function requestReload() {
  if (state.busy || state.saveUnknown) return;
  if (state.regenerationPending) {
    showModal('Regeneration required', 'These changes are already saved in the source files. Reload would show the older generated dataset, not undo those saved changes. Repair the pins or retry regeneration first.', false);
    return;
  }
  if (state.pending.length && !window.confirm('Discard all unsaved changes and reload from disk?')) return;
  state.busy = true;
  renderTray(); updateSaveBtn();
  try { await reload(); }
  catch { toast('Reload failed. Your working changes have been kept.', 'err'); }
  finally { state.busy = false; renderTray(); updateSaveBtn(); }
}

function discardPending() {
  if (state.busy || state.saveUnknown || !state.pending.length) return;
  if (!window.confirm('Discard all unsaved changes? Changes already saved to source files will remain.')) return;
  const features = Object.entries(state.orig).filter(([id]) => !isAdd(id)).map(([id, original]) => ({
    ...state.byId[id], id,
    geometry: { type: 'Point', coordinates: original.coords.slice() },
    properties: { ...original.props },
  }));
  state.pending = [];
  replaceFeatures(features);
}

function fillCategorySelect() {
  const sel = $('f-category');
  sel.innerHTML = '';
  state.categories.forEach((c) => {
    const o = document.createElement('option');
    o.value = c; o.textContent = c; sel.appendChild(o);
  });
}

function setMode(mode) {
  state.mode = mode;
  $('mode-select').classList.toggle('active', mode === 'select');
  $('mode-add').classList.toggle('active', mode === 'add');
  if (map) map.getContainer().style.cursor = mode === 'add' ? 'crosshair' : '';
}

// Create a new (curated) pin with a temp `new:` id + pending add op. Shared by the
// map's add mode and Excel import. Returns the temp id.
function addPin(coords, data) {
  const id = 'new:' + (++state.addSeq);
  const props = {
    name: (data && data.name) || '',
    category: (data && data.category) || state.categories[0],
    ...((data && data.fields) || {}),
  };
  const f = { type: 'Feature', id, geometry: { type: 'Point', coordinates: coords }, properties: props };
  state.byId[id] = f;
  state.orig[id] = { coords: coords.slice(), props: {} };
  const add = { op: 'add', id, name: props.name, category: props.category, coordinates: coords, fields: {} };
  ['address', 'phone', 'website', 'hours'].forEach((k) => { if (props[k]) add.fields[k] = props[k]; });
  state.pending.push(add);
  addMarker(f);
  return id;
}

function onMapClick(e) {
  if (state.busy || state.saveUnknown || state.mode !== 'add') return;
  const id = addPin([e.latlng.lng, e.latlng.lat], { category: state.categories[0] });
  setMode('select');
  selectPin(id);
  renderTray(); updateSaveBtn();
  toast('New pin placed -- enter name + category, then Apply', 'ok');
}

/* ---- Excel export / import ------------------------------------------- */

function exportXlsx() { window.location.href = '/api/export.xlsx'; }

// Feed server-diffed edit ops into the pending tray (reusing the manual recorders).
function ingestEdits(edits) {
  if (state.busy || state.saveUnknown) return 0;
  let n = 0;
  edits.forEach((e) => {
    if (e.op === 'add') { addPin(e.coordinates, { name: e.name, category: e.category, fields: e.fields }); n++; }
    else if (!state.byId[e.id]) { /* unknown id -- skip */ }
    else if (e.op === 'move') { recordMove(e.id, e.coordinates); n++; }
    else if (e.op === 'edit') { recordFieldEdit(e.id, e.fields); n++; }
    else if (e.op === 'delete') { recordDelete(e.id); n++; }
  });
  renderTray(); updateSaveBtn();
  return n;
}

async function importFile(file) {
  const fd = new FormData();
  fd.append('file', file);
  toast('Reading the workbook...', 'ok');
  const r = await fetch('/api/import', { method: 'POST', body: fd });   // wrapper adds CSRF; no Content-Type so boundary is kept
  const data = await r.json();
  if (!data.ok) { toast('Import failed: ' + (data.error || ''), 'err'); return; }
  const n = ingestEdits(data.edits || []);
  if (data.warnings && data.warnings.length) {
    showModal(`Imported ${n} change(s), ${data.warnings.length} warning(s)`,
      `${n} change(s) added to Pending -- review and Save.\n\nWarnings:\n` + data.warnings.join('\n'), false);
  } else if (n) {
    toast(`Imported ${n} change(s) into Pending -- review, then Save`, 'ok');
  } else {
    toast('No changes found in that workbook', 'ok');
  }
}

function search(q) {
  q = q.trim().toLowerCase();
  Object.entries(state.byId).forEach(([id, f]) => {
    const m = state.markers[id];
    if (!m) return;
    const hit = !q || (f.properties.name || '').toLowerCase().includes(q);
    m.setOpacity(hit ? 1 : 0.15);
  });
}

/* ---- init ------------------------------------------------------------- */

function initMap() {
  map = L.map('map', { center: [42.999, -83.616], zoom: 13 });
  L.tileLayer(
    'https://imagery.michigan.gov/server/rest/services/Michigan_imagery_public/MapServer/tile/{z}/{y}/{x}',
    { maxZoom: 19, attribution: 'State of Michigan imagery' },
  ).addTo(map);
  L.tileLayer(
    'https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}',
    { maxZoom: 19, opacity: 0.9 },
  ).addTo(map);
  map.on('click', onMapClick);

  getJSON('/api/boundary').then((b) => {
    if (b && b.type) {
      boundaryLayer = L.geoJSON(b, {
        style: { color: '#c8a24a', weight: 2, fill: false },
      }).addTo(map);
    }
  }).catch(() => {});
}

function wireUI() {
  $('mode-select').addEventListener('click', () => setMode('select'));
  $('mode-add').addEventListener('click', () => setMode('add'));
  $('reload').addEventListener('click', requestReload);
  $('export').addEventListener('click', exportXlsx);
  $('import').addEventListener('click', () => $('import-file').click());
  $('import-file').addEventListener('change', (e) => {
    const f = e.target.files[0];
    if (f) importFile(f);
    e.target.value = '';                 // allow re-importing the same filename
  });
  $('apply-fields').addEventListener('click', applyFields);
  $('delete-pin').addEventListener('click', deletePin);
  $('panel-close').addEventListener('click', closePanel);
  $('save').addEventListener('click', save);
  $('discard-all').addEventListener('click', discardPending);
  $('publish').addEventListener('click', publish);
  $('modal-close').addEventListener('click', closeModal);
  $('search').addEventListener('input', (e) => search(e.target.value));
}

window.addEventListener('DOMContentLoaded', async () => {
  initMap();
  wireUI();
  await reload();
});
