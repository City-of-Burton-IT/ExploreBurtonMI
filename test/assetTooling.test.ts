import { createRequire } from 'node:module';
import { describe, expect, it } from 'vitest';

// Follow the asset generator's real dependency resolution, including the
// CommonJS -> ESM boundary introduced by the patched selector parser.
const assetsRequire = createRequire(import.meta.resolve('@capacitor/assets'));
const htmlRequire = createRequire(assetsRequire.resolve('node-html-parser'));
const selectorRequire = createRequire(htmlRequire.resolve('css-select'));
const html = assetsRequire('node-html-parser') as typeof import('node-html-parser');
const selector = selectorRequire('css-what') as typeof import('css-what');

describe('asset generator selector compatibility', () => {
  it('supports the PWA generator table and size selectors', () => {
    const document = html.parse(`
      <main><section><div class="row"><div class="column"><table>
        <tr><td>Phone</td><td>390pt (1170 px wide)</td></tr>
        <tr><td>Tablet</td><td>820pt (1640 px wide)</td></tr>
      </table></div></div></section></main>
    `);
    const table = document.querySelector('main > section .row > .column table');
    expect(table).not.toBeNull();
    expect(table!.querySelectorAll('tr > td:nth-child(2)').map((cell) => cell.textContent))
      .toEqual(['390pt (1170 px wide)', '820pt (1640 px wide)']);
  });

  it('rejects raw rule boundaries and preserves escaped selector delimiters', () => {
    expect(() => selector.parse('.scope }body{color:red}x')).toThrow();
    const escaped = String.raw`.scope\{\} body`;
    expect(selector.stringify(selector.parse(escaped))).toBe(escaped);
  });
});
