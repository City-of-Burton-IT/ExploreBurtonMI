import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const config = JSON.parse(readFileSync('public/config.json', 'utf8')) as {
  tiles: { url: string; overlays?: { url: string }[] };
};
const html = readFileSync('index.html', 'utf8');
const policy = html.match(/<meta\s+http-equiv="Content-Security-Policy"\s+content="([^"]+)"/)?.[1];
const directives = new Map(
  policy?.split(';').map((directive) => {
    const [name, ...sources] = directive.trim().split(/\s+/);
    return [name, sources] as const;
  }),
);
const tileOrigins = [...new Set(
  [config.tiles, ...(config.tiles.overlays ?? [])].map((tile) => new URL(tile.url).origin),
)];

describe('basemap content security policy', () => {
  it('permits every configured basemap and reference origin for image loading and worker fetches', () => {
    expect(policy).toBeTruthy();
    expect(tileOrigins.length).toBeGreaterThan(0);
    for (const origin of tileOrigins) {
      // Leaflet uses img-src; the deployed service worker's tile-cache fetch uses
      // connect-src from the CSP response header. The header must match this policy.
      expect(directives.get('img-src'), `image tile origin ${origin}`).toContain(origin);
      expect(directives.get('connect-src'), `worker tile origin ${origin}`).toContain(origin);
    }
  });
});
