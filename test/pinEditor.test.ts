import { readFileSync } from 'node:fs';
import { createContext, runInContext } from 'node:vm';
import { describe, expect, it, vi } from 'vitest';

// Execute the shipped editor, including its real event handlers. DOM/Leaflet and
// HTTP are adapters only; save/reload/edit logic is never copied into the test.
const source = readFileSync(new URL('../apps/pin-editor/static/editor.js', import.meta.url), 'utf8');

class Element {
  textContent = '';
  className = '';
  hidden = false;
  disabled = false;
  value = '';
  title = '';
  innerHTML = '';
  children: Element[] = [];
  events = new Map<string, (...args: any[]) => unknown>();
  classList = { toggle: vi.fn() };
  append(...children: Element[]) { this.children.push(...children); }
  appendChild(child: Element) { this.children.push(child); }
  addEventListener(name: string, fn: (...args: any[]) => unknown) { this.events.set(name, fn); }
}

function feature(id = 'osm:one', name = 'Original pin') {
  return { type: 'Feature', id, geometry: { type: 'Point', coordinates: [-83.6, 43] },
    properties: { name, category: 'shop', address: '1 Main St' } };
}

const clone = (value: unknown) => JSON.parse(JSON.stringify(value));

async function editor() {
  const elements = new Map<string, Element>();
  const element = (id: string) => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id)!;
  };
  const layers = new Set<unknown>();
  const map = { removeLayer: (m: unknown) => layers.delete(m), getContainer: () => ({ style: {} }) };
  const responses: Record<string, unknown | (() => unknown)> = {
    '/api/data': { features: [feature()], categories: ['shop'], bbox: [-84, 42, -83, 44] },
    '/api/save': { ok: true, applied: 1, addIds: {} },
    '/api/regenerate': { ok: true, before: 1, after: 1 },
    '/api/diff': { diff: '1 file changed' },
  };
  const fetch = vi.fn(async (url: string, init?: { body?: string }) => {
    const response = responses[url];
    const value = typeof response === 'function' ? await response() : response;
    if (value instanceof Error) throw value;
    if (value === undefined) throw new Error(`Unexpected request ${url}`);
    const reply = value as { httpStatus?: number; body?: unknown };
    const status = reply?.httpStatus ?? 200;
    return { ok: status < 400, status,
      json: async () => clone(reply?.httpStatus ? reply.body : value), init };
  });
  const confirm = vi.fn(() => true);
  const context = createContext({
    document: { getElementById: element, createElement: () => new Element() },
    window: { addEventListener: vi.fn(), confirm },
    fetch, testMap: map,
    setTimeout: () => 1, clearTimeout: vi.fn(),
    L: {
      divIcon: (options: unknown) => options,
      marker: (coords: number[], options: unknown) => {
        const marker = {
          options, coords,
          on: () => marker,
          addTo: () => { layers.add(marker); return marker; },
          setIcon: vi.fn(),
          setLatLng: (next: number[]) => { marker.coords = next; },
          getLatLng: () => ({ lat: marker.coords[0], lng: marker.coords[1] }),
          setOpacity: vi.fn(),
        };
        return marker;
      },
    },
  });
  runInContext(source + '\nmap = testMap; wireUI(); globalThis.editor = { state, reload, requestReload, save, publish, addPin, recordMove, recordFieldEdit, recordDelete, discardPending };', context);
  const api = context.editor as any;
  await api.reload();
  const requestsTo = (url: string) => fetch.mock.calls.filter(([path]) => path === url);
  return { api, element, fetch, responses, confirm, layers, requestsTo };
}

describe('pin editor save/rebuild recovery', () => {
  it('keeps saved additions visible with their assigned ids and retries only regeneration', async () => {
    const e = await editor();
    e.api.addPin([-83.61, 43.01], { name: 'New cafe', category: 'shop' });
    e.responses['/api/save'] = { ok: true, applied: 1, addIds: { 'new:1': 'manual:new-cafe' } };
    e.responses['/api/regenerate'] = { ok: false, returncode: 1, stderr: 'Invalid location' };

    await e.api.save();

    expect(e.api.state.byId['manual:new-cafe'].properties.name).toBe('New cafe');
    expect(e.api.state.byId['new:1']).toBeUndefined();
    expect(e.api.state.pending).toHaveLength(0);
    expect(e.api.state.regenerationPending).toBe(true);
    expect(e.element('save').textContent).toBe('Retry regeneration');
    expect(e.element('save').disabled).toBe(false);
    expect(e.element('publish').hidden).toBe(true);
    expect(e.element('save-state').textContent).toContain('Source files are saved on disk');
    expect(JSON.parse(e.requestsTo('/api/save')[0][1]!.body!).edits[0].id).toBe('new:1');

    await e.api.save();

    expect(e.requestsTo('/api/save')).toHaveLength(1);
    expect(e.requestsTo('/api/regenerate')).toHaveLength(2);
    expect(e.api.state.byId['manual:new-cafe']).toBeDefined();
  });

  it('saves repairs against assigned ids instead of adding duplicate pins', async () => {
    const e = await editor();
    e.api.addPin([-83.61, 43.01], { name: 'New cafe', category: 'shop' });
    e.responses['/api/save'] = { ok: true, addIds: { 'new:1': 'manual:new-cafe' } };
    e.responses['/api/regenerate'] = { ok: false, returncode: 1 };
    await e.api.save();

    e.api.recordMove('manual:new-cafe', [-83.62, 43.02]);
    e.api.recordFieldEdit('manual:new-cafe', { name: 'Corrected cafe' });
    e.responses['/api/save'] = { ok: true, addIds: {} };
    await e.api.save();

    const edits = JSON.parse(e.requestsTo('/api/save')[1][1]!.body!).edits;
    expect(edits.map((op: any) => op.op)).toEqual(['move', 'edit']);
    expect(edits.every((op: any) => op.id === 'manual:new-cafe')).toBe(true);
    expect(e.api.state.orig['manual:new-cafe'].props.name).toBe('Corrected cafe');
  });

  it('clears regeneration state and refreshes generated pins only after successful rebuild', async () => {
    const e = await editor();
    e.api.recordFieldEdit('osm:one', { name: 'Saved name' });
    e.responses['/api/regenerate'] = { ok: false, returncode: 1 };
    await e.api.save();
    e.responses['/api/regenerate'] = { ok: true, before: 1, after: 1 };
    e.responses['/api/data'] = { features: [feature('osm:one', 'Saved name')], categories: ['shop'], bbox: null };

    await e.api.save();

    expect(e.requestsTo('/api/save')).toHaveLength(1);
    expect(e.api.state.regenerationPending).toBe(false);
    expect(e.api.state.byId['osm:one'].properties.name).toBe('Saved name');
    expect(e.element('publish').hidden).toBe(false);
    expect(e.element('save').disabled).toBe(true);
  });

  it('does not replay a save when the response is lost', async () => {
    const e = await editor();
    e.api.addPin([-83.61, 43.01], { name: 'Possibly saved', category: 'shop' });
    e.responses['/api/save'] = new Error('Response lost after write');
    await e.api.save();
    await e.api.save();
    await e.api.requestReload();

    expect(e.requestsTo('/api/save')).toHaveLength(1);
    expect(e.requestsTo('/api/regenerate')).toHaveLength(0);
    expect(e.api.state.saveUnknown).toBe(true);
    expect(e.api.state.pending).toHaveLength(1);
    expect(e.api.state.byId['new:1']).toBeDefined();
    expect(e.element('save').disabled).toBe(true);
    expect(e.element('save-state').textContent).toContain('save result is unknown');
  });

  it('stops if a saved addition response lacks its authoritative id', async () => {
    const e = await editor();
    e.api.addPin([-83.61, 43.01], { name: 'Saved but unidentified', category: 'shop' });
    await e.api.save();
    await e.api.save();
    expect(e.requestsTo('/api/save')).toHaveLength(1);
    expect(e.api.state.saveUnknown).toBe(true);
    expect(e.element('modal-title').textContent).toBe('Saved; pin ids unavailable');
  });

  it.each([
    { httpStatus: 500, body: { error: 'Source write failed halfway through' } },
    {},
    null,
  ])('treats server failures and invalid save receipts as uncertain, without replay', async (reply) => {
    const e = await editor();
    e.api.recordFieldEdit('osm:one', { name: 'May be saved' });
    e.responses['/api/save'] = reply;
    await e.api.save();
    await e.api.save();
    expect(e.api.state.saveUnknown).toBe(true);
    expect(e.api.state.pending).toHaveLength(1);
    expect(e.requestsTo('/api/save')).toHaveLength(1);
    expect(e.requestsTo('/api/regenerate')).toHaveLength(0);
  });

  it('keeps a known rejected save editable and permits a corrected retry', async () => {
    const e = await editor();
    e.api.recordFieldEdit('osm:one', { name: 'Rejected name' });
    e.responses['/api/save'] = { httpStatus: 400, body: { error: 'Invalid edit' } };
    await e.api.save();
    expect(e.api.state.saveUnknown).toBe(false);
    expect(e.api.state.pending).toHaveLength(1);
    expect(e.element('save').disabled).toBe(false);
    expect(e.requestsTo('/api/regenerate')).toHaveLength(0);

    e.api.recordFieldEdit('osm:one', { name: 'Corrected name' });
    e.responses['/api/save'] = { ok: true, addIds: {} };
    await e.api.save();
    expect(e.requestsTo('/api/save')).toHaveLength(2);
    expect(JSON.parse(e.requestsTo('/api/save')[1][1]!.body!).edits[0].fields.name).toBe('Corrected name');
  });

  it('offers regeneration retry after a lost rebuild response without resaving sources', async () => {
    const e = await editor();
    e.api.recordDelete('osm:one');
    e.responses['/api/regenerate'] = new Error('Rebuild response lost');
    await e.api.save();
    await e.api.save();
    expect(e.requestsTo('/api/save')).toHaveLength(1);
    expect(e.requestsTo('/api/regenerate')).toHaveLength(2);
    expect(e.api.state.byId['osm:one']).toBeUndefined();
    expect(e.api.state.regenerationPending).toBe(true);
  });

  it('blocks concurrent edit/save operations while a source write is in flight', async () => {
    const e = await editor();
    e.api.recordFieldEdit('osm:one', { name: 'First edit' });
    let complete!: (value: unknown) => void;
    e.responses['/api/save'] = () => new Promise((resolve) => { complete = resolve; });
    const saving = e.api.save();
    e.api.recordFieldEdit('osm:one', { name: 'Invisible second edit' });
    await e.api.save();
    complete({ ok: true, addIds: {} });
    await saving;
    expect(e.requestsTo('/api/save')).toHaveLength(1);
    expect(JSON.parse(e.requestsTo('/api/save')[0][1]!.body!).edits[0].fields.name).toBe('First edit');
  });

  it('restores Publish after a lost response without automatically repeating the operation', async () => {
    const e = await editor();
    e.responses['/api/publish'] = new Error('Response lost after push');
    await e.api.publish();
    expect(e.requestsTo('/api/publish')).toHaveLength(1);
    expect(e.element('publish').disabled).toBe(false);
    expect(e.element('toast').textContent).toContain('Publish result unconfirmed');
    expect(e.element('toast').textContent).toContain('not repeated automatically');
  });
});

describe('pin editor reload/discard', () => {
  it.each(['add', 'move', 'edit', 'delete'])('canceling Reload preserves pending %s and its working map', async (op) => {
    const e = await editor();
    if (op === 'add') e.api.addPin([-83.61, 43.01], { name: 'New pin', category: 'shop' });
    if (op === 'move') e.api.recordMove('osm:one', [-83.61, 43.01]);
    if (op === 'edit') e.api.recordFieldEdit('osm:one', { name: 'Changed pin' });
    if (op === 'delete') e.api.recordDelete('osm:one');
    const pending = clone(e.api.state.pending);
    const features = clone(e.api.state.byId);
    const markers = Object.values(e.api.state.markers);
    e.confirm.mockReturnValue(false);

    await e.element('reload').events.get('click')!();

    expect(e.confirm).toHaveBeenCalledOnce();
    expect(e.api.state.pending).toEqual(pending);
    expect(e.api.state.byId).toEqual(features);
    expect(Object.values(e.api.state.markers)).toEqual(markers);
    expect(e.requestsTo('/api/data')).toHaveLength(1);
  });

  it('confirmed Reload clears operations together with the working map', async () => {
    const e = await editor();
    e.api.recordDelete('osm:one');
    e.api.addPin([-83.61, 43.01], { name: 'New pin', category: 'shop' });
    await e.api.requestReload();
    expect(e.api.state.pending).toHaveLength(0);
    expect(Object.keys(e.api.state.byId)).toEqual(['osm:one']);
    expect(Object.keys(e.api.state.markers)).toEqual(['osm:one']);
    expect(e.element('save').disabled).toBe(true);
  });

  it('a failed reload preserves working features and pending operations', async () => {
    const e = await editor();
    e.api.recordFieldEdit('osm:one', { name: 'Keep me' });
    e.responses['/api/data'] = new Error('Offline');
    await e.api.requestReload();
    expect(e.api.state.pending).toHaveLength(1);
    expect(e.api.state.byId['osm:one'].properties.name).toBe('Keep me');
    expect(e.element('toast').textContent).toContain('working changes have been kept');
  });

  it('does not reload stale generated pins after saved sources fail regeneration', async () => {
    const e = await editor();
    e.api.recordFieldEdit('osm:one', { name: 'Saved source name' });
    e.responses['/api/regenerate'] = { ok: false, returncode: 1 };
    await e.api.save();
    await e.api.requestReload();
    expect(e.requestsTo('/api/data')).toHaveLength(1);
    expect(e.api.state.byId['osm:one'].properties.name).toBe('Saved source name');
    expect(e.element('modal-title').textContent).toBe('Regeneration required');
  });

  it('discarding a repair returns to the saved-source baseline, not stale generated data', async () => {
    const e = await editor();
    e.api.recordFieldEdit('osm:one', { name: 'Saved source name' });
    e.responses['/api/regenerate'] = { ok: false, returncode: 1 };
    await e.api.save();
    e.api.recordFieldEdit('osm:one', { name: 'Unsaved repair' });
    e.api.addPin([-83.61, 43.01], { name: 'Unsaved addition', category: 'shop' });

    e.api.discardPending();

    expect(Object.keys(e.api.state.byId)).toEqual(['osm:one']);
    expect(e.api.state.byId['osm:one'].properties.name).toBe('Saved source name');
    expect(e.api.state.pending).toHaveLength(0);
    expect(e.api.state.regenerationPending).toBe(true);
    expect(e.requestsTo('/api/data')).toHaveLength(1);
  });
});
