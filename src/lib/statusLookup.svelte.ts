import { fetchStatus, type StatusResult, type TrackKind } from './track';

export function parseStatusHash(hash: string): { token: string; kind: TrackKind } | null {
  if (!/^#?status(?:\?|$)/.test(hash)) return null;
  const params = new URLSearchParams(hash.replace(/^#?status\??/, ''));
  const token = params.get('t');
  if (!token) return null;
  return { token, kind: params.get('k') === 'listing' ? 'listing' : 'report' };
}

/** One current route owns the displayed result; obsolete requests cannot replace it. */
export function createStatusLookup(fetcher: typeof fetchStatus = fetchStatus) {
  let loading = $state(false);
  let result = $state<StatusResult | null>(null);
  let generation = 0;

  return {
    get loading() { return loading; },
    get result() { return result; },
    cancel() { generation += 1; },
    async load(url: string, hash: string): Promise<void> {
      const request = ++generation;
      const query = parseStatusHash(hash);
      result = null;
      if (!url || !query) {
        loading = false;
        result = { found: false };
        return;
      }
      loading = true;
      let next: StatusResult;
      try {
        next = await fetcher(url, query.token, query.kind);
      } catch {
        next = { found: false };
      }
      if (request !== generation) return;
      result = next;
      loading = false;
    },
  };
}
