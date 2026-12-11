import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const native = vi.hoisted(() => ({
  subscribeToTopic: vi.fn(),
  unsubscribeFromTopic: vi.fn(),
}));

vi.mock('@capacitor/core', () => ({ Capacitor: { isNativePlatform: () => true } }));
vi.mock('@capacitor-firebase/messaging', () => ({ FirebaseMessaging: native }));
vi.mock('../src/lib/store.svelte', () => ({ showPushBanner: vi.fn() }));
vi.mock('../src/lib/deepLinks', () => ({ applyRoute: vi.fn() }));

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((r) => { resolve = r; });
  return { promise, resolve };
}

beforeEach(() => {
  vi.resetModules();
  native.subscribeToTopic.mockReset().mockResolvedValue(undefined);
  native.unsubscribeFromTopic.mockReset().mockResolvedValue(undefined);
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
  });
});

afterEach(() => { vi.unstubAllGlobals(); });

describe('native notification preference ordering', () => {
  it.each([true, false])('preserves opt-outs when subscribe is requested first: %s', async (subscribeFirst) => {
    const push = await import('../src/lib/push');
    localStorage.setItem(push.PUSH_PREFS_KEY, '["alerts","service"]');
    const first = deferred();
    if (subscribeFirst) native.subscribeToTopic.mockImplementationOnce(() => first.promise);
    else native.unsubscribeFromTopic.mockImplementationOnce(() => first.promise);

    const a = subscribeFirst ? push.setTopic('meetings', true) : push.setTopic('alerts', false);
    const b = subscribeFirst ? push.setTopic('alerts', false) : push.setTopic('meetings', true);
    await vi.waitFor(() => expect(
      native.subscribeToTopic.mock.calls.length + native.unsubscribeFromTopic.mock.calls.length,
    ).toBe(1));
    // The second request cannot complete against a snapshot older than the first.
    first.resolve();
    expect(await Promise.all([a, b])).toEqual([true, true]);
    expect([...push.loadPrefs()].sort()).toEqual(['meetings', 'service']);

    native.subscribeToTopic.mockClear();
    native.unsubscribeFromTopic.mockClear();
    await push.syncSubscriptions();
    expect(native.subscribeToTopic.mock.calls.map(([x]) => x.topic).sort()).toEqual(['meetings', 'service']);
    expect(native.unsubscribeFromTopic).toHaveBeenCalledWith({ topic: 'alerts' });
  });

  it('does not let launch synchronization restore a later opt-out', async () => {
    const push = await import('../src/lib/push');
    localStorage.setItem(push.PUSH_PREFS_KEY, '["alerts"]');
    const started = deferred();
    native.subscribeToTopic.mockImplementationOnce(() => started.promise);
    const sync = push.syncSubscriptions();
    const optOut = push.setTopic('alerts', false);
    await vi.waitFor(() => expect(native.subscribeToTopic).toHaveBeenCalledWith({ topic: 'alerts' }));
    expect(native.unsubscribeFromTopic).not.toHaveBeenCalled();
    started.resolve();
    await sync;
    expect(await optOut).toBe(true);
    expect([...push.loadPrefs()]).toEqual([]);
    expect(native.unsubscribeFromTopic.mock.calls.at(-1)).toEqual([{ topic: 'alerts' }]);
  });

  it('keeps a failed choice unchanged without blocking the next update', async () => {
    const push = await import('../src/lib/push');
    localStorage.setItem(push.PUSH_PREFS_KEY, '["alerts"]');
    native.unsubscribeFromTopic.mockRejectedValueOnce(new Error('bridge unavailable'));
    expect(await Promise.all([push.setTopic('alerts', false), push.setTopic('meetings', true)]))
      .toEqual([false, true]);
    expect([...push.loadPrefs()].sort()).toEqual(['alerts', 'meetings']);
  });

  it('reconciles missing preferences by removing obsolete native subscriptions', async () => {
    const push = await import('../src/lib/push');
    native.unsubscribeFromTopic.mockRejectedValueOnce(new Error('one topic failed'));
    await push.syncSubscriptions();
    expect(native.subscribeToTopic).not.toHaveBeenCalled();
    expect(native.unsubscribeFromTopic.mock.calls.map(([x]) => x.topic)).toEqual(['alerts', 'service', 'meetings']);
    expect([...push.loadPrefs()]).toEqual([]);
  });
});
