import { Capacitor } from '@capacitor/core';

// Shared CSV helpers for the dashboards: charts and per-item tables both export
// their displayed values as a downloadable CSV. Pure serialization is split from
// the browser download so it can be unit-tested.

/** Slugify a title into a safe filename stem (e.g. "Largest districts (acres)"
 *  -> "largest-districts-acres"); falls back to "data" if nothing remains. */
export function csvSlug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'data';
}

/** Prefix text cells that start with = + - @ (or a tab/CR) with a single quote so
 *  spreadsheet apps show them as text. Plain numbers (e.g. -5, +1.5) are left as-is. */
export function prefixFormulaCell(s: string): string {
  if (!/^[=+\-@\t\r]/.test(s)) return s;
  if (/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(s)) return s;
  return `'${s}`;
}

/** Serialize arbitrary rows to CSV text (CRLF line endings). Fields containing a
 *  comma, quote, or newline are quoted and embedded quotes doubled. Text cells that
 *  start with = + - @ are prefixed with a single quote. An empty row
 *  ([]) becomes a blank line -- handy as a section separator. */
export function csvRows(rows: string[][]): string {
  const esc = (raw: string) => {
    const s = prefixFormulaCell(raw);
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return rows.map((r) => r.map(esc).join(',')).join('\r\n');
}

/** Serialize a header row + data rows to CSV text. */
export function toCsv(headers: string[], rows: string[][]): string {
  return csvRows([headers, ...rows]);
}

/** In the native app a blob/anchor download is silently ignored by the Android
 *  WebView, so write the file to the app cache and open the system share sheet
 *  (Save to Files, Drive, email...). Plugins load lazily so the web bundle
 *  only pays for them on native. */
async function shareCsvNative(name: string, csv: string): Promise<void> {
  const [{ Filesystem, Directory, Encoding }, { Share }] = await Promise.all([
    import('@capacitor/filesystem'),
    import('@capacitor/share'),
  ]);
  const { uri } = await Filesystem.writeFile({
    path: name,
    data: csv,
    directory: Directory.Cache,
    encoding: Encoding.UTF8,
  });
  await Share.share({ title: name, files: [uri] });
}

/** Trigger a download of pre-serialized CSV text as `<filename>.csv`. */
export function downloadCsvText(filename: string, csv: string): void {
  const name = filename.endsWith('.csv') ? filename : `${filename}.csv`;
  if (Capacitor.isNativePlatform()) {
    shareCsvNative(name, csv).catch((e) => console.error('CSV share failed', e));
    return;
  }
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/** Trigger a browser download of the given table as `<filename>.csv`. */
export function downloadCsv(filename: string, headers: string[], rows: string[][]): void {
  downloadCsvText(filename, toCsv(headers, rows));
}
