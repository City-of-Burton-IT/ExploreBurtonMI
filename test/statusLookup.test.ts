import { describe, expect, it, vi } from 'vitest';
import { createStatusLookup, parseStatusHash } from '../src/lib/statusLookup.svelte';
import type { StatusResult } from '../src/lib/track';

function deferred() {
  let resolve!: (value: StatusResult) => void;
  const promise = new Promise<StatusResult>((done) => { resolve = done; });
  return { promise, resolve };
}

describe('status route lookup', () => {
  it('parses the current request kind/token and rejects unrelated or empty routes', () => {
    expect(parseStatusHash('#status?t=A%2DB&k=listing')).toEqual({ token: 'A-B', kind: 'listing' });
    expect(parseStatusHash('#status?t=A')).toEqual({ token: 'A', kind: 'report' });
    expect(parseStatusHash('#status?t=')).toBeNull();
    expect(parseStatusHash('#map?t=A')).toBeNull();
  });

  it('loads each tracking token and clears the prior visible result immediately', async () => {
    const second = deferred();
    const fetcher = vi.fn()
      .mockResolvedValueOnce({ found: true, recap: 'A' })
      .mockReturnValueOnce(second.promise);
    const lookup = createStatusLookup(fetcher);
    await lookup.load('/read', '#status?t=A&k=report');
    expect(lookup.result?.recap).toBe('A');
    const next = lookup.load('/read', '#status?t=B&k=listing');
    expect(lookup.result).toBeNull();
    expect(lookup.loading).toBe(true);
    expect(fetcher).toHaveBeenLastCalledWith('/read', 'B', 'listing');
    second.resolve({ found: true, recap: 'B' });
    await next;
    expect(lookup.result?.recap).toBe('B');
    expect(lookup.loading).toBe(false);
  });

  it.each([true, false])('keeps the latest token when stale response arrives first=%s', async (staleFirst) => {
    const first = deferred();
    const second = deferred();
    const fetcher = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const lookup = createStatusLookup(fetcher);
    const loadA = lookup.load('/read', '#status?t=A');
    const loadB = lookup.load('/read', '#status?t=B');
    if (staleFirst) {
      first.resolve({ found: true, recap: 'A' });
      await loadA;
      expect(lookup.result).toBeNull();
      expect(lookup.loading).toBe(true);
    }
    second.resolve({ found: true, recap: 'B' });
    await loadB;
    first.resolve({ found: true, recap: 'A' });
    await loadA;
    expect(lookup.result).toEqual({ found: true, recap: 'B' });
    expect(lookup.loading).toBe(false);
  });

  it('invalidates outstanding responses on teardown and on invalid route changes', async () => {
    const response = deferred();
    const fetcher = vi.fn().mockReturnValue(response.promise);
    const lookup = createStatusLookup(fetcher);
    const request = lookup.load('/read', '#status?t=A');
    lookup.cancel();
    await lookup.load('/read', '#status');
    response.resolve({ found: true, recap: 'A' });
    await request;
    expect(lookup.result).toEqual({ found: false });
    expect(lookup.loading).toBe(false);
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('renders an unavailable lookup without leaving an old request visible', async () => {
    const lookup = createStatusLookup(vi.fn().mockRejectedValue(new Error('offline')));
    await lookup.load('/read', '#status?t=A');
    expect(lookup.result).toEqual({ found: false });
    expect(lookup.loading).toBe(false);
  });
});
