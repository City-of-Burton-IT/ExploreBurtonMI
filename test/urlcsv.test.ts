import { describe, it, expect } from 'vitest';
import { safeHref } from '../src/lib/templates';
import { toCsv } from '../src/lib/csv';

describe('safeHref scheme check', () => {
  it('keeps relative paths, anchors and allowed schemes', () => {
    expect(safeHref('/guide#top')).toBe('/guide#top');
    expect(safeHref('#x')).toBe('#x');
    expect(safeHref('https://burtonmi.gov/')).toBe('https://burtonmi.gov/');
    expect(safeHref('mailto:a@b.co')).toBe('mailto:a@b.co');
  });
  it('rejects scheme-relative URLs', () => {
    expect(safeHref('//example.test/x')).toBe('#');
  });
  it('rejects other schemes, including with embedded control characters', () => {
    expect(safeHref('javascript:alert(1)')).toBe('#');
    expect(safeHref('java\tscript:alert(1)')).toBe('#');
    expect(safeHref('\u0001javascript:alert(1)')).toBe('#');
    expect(safeHref('/\t/example.test')).toBe('#');
  });
});

describe('csv formula-leading cells', () => {
  it('prefixes text cells starting with = + - @', () => {
    expect(toCsv(['X'], [['=SUM(A1)'], ['+cmd'], ['-cmd'], ['@name']])).toBe(
      "X\r\n'=SUM(A1)\r\n'+cmd\r\n'-cmd\r\n'@name",
    );
  });
  it('leaves plain numbers and ordinary text alone', () => {
    expect(toCsv(['X'], [['-5'], ['+1.5'], ['3'], ['-0.25'], ['Main St']])).toBe(
      'X\r\n-5\r\n+1.5\r\n3\r\n-0.25\r\nMain St',
    );
  });
  it('still quotes prefixed cells that contain a comma', () => {
    expect(toCsv(['X'], [['=a,b']])).toBe("X\r\n\"'=a,b\"");
  });
});
