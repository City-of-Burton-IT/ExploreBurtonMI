import { describe, it, expect } from 'vitest';
import { photoFileName } from '../src/lib/photoName';

describe('photoFileName', () => {
  it('swaps the extension for .jpg', () => {
    expect(photoFileName('IMG_0001.HEIC')).toBe('IMG_0001.jpg');
  });
  it('drops path segments', () => {
    expect(photoFileName('C:\\Users\\me\\pic.png')).toBe('pic.jpg');
    expect(photoFileName('../../etc/pic.png')).toBe('pic.jpg');
  });
  it('replaces characters outside [A-Za-z0-9._-]', () => {
    expect(photoFileName('my pic (1)#?.png')).toMatch(/^[A-Za-z0-9._-]+\.jpg$/);
  });
  it('falls back to photo for empty or fully stripped names', () => {
    expect(photoFileName('')).toBe('photo.jpg');
    expect(photoFileName(undefined)).toBe('photo.jpg');
    expect(photoFileName('...png')).toBe('photo.jpg');
  });
  it('caps length', () => {
    expect(photoFileName('a'.repeat(300) + '.png').length).toBeLessThanOrEqual(84);
  });
});
