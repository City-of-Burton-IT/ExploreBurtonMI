/** Attachment file name for a resized photo: base name only, ASCII-safe, always .jpg. */
export function photoFileName(original: string | undefined): string {
  const base = (original || '').split(/[\\/]/).pop() ?? '';
  const stem = base
    .replace(/\.[^.]*$/, '')
    .replace(/[^A-Za-z0-9._-]+/g, '_')
    .replace(/^[._]+/, '')
    .slice(0, 80);
  return (stem || 'photo') + '.jpg';
}
