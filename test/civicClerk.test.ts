import { describe, expect, it } from 'vitest';
import { detroitDateIso, detroitWallClockIso, validateCivicClerkEvents } from '../src/lib/guide/civicClerk';

const event = {
  id: 42,
  eventName: 'City Council',
  startDateTime: '2026-07-20T19:00:00Z',
  categoryName: 'Council',
  agendaId: 7,
  mediaStreamPath: '/stream/42',
};

describe('CivicClerk response validation', () => {
  it('accepts and normalizes valid events', () => {
    expect(validateCivicClerkEvents({ value: [event] }, 'upcoming')).toEqual([event]);
    expect(
      validateCivicClerkEvents(
        { value: [{ ...event, categoryName: null, agendaId: 0, mediaStreamPath: '' }] },
        'recent',
      ),
    ).toEqual([{ id: 42, eventName: 'City Council', startDateTime: event.startDateTime }]);
  });

  it.each([
    null,
    {},
    { value: [{ ...event, id: 0 }] },
    { value: [{ ...event, eventName: '' }] },
    { value: [{ ...event, startDateTime: 'not-a-date' }] },
    { value: [event, event] },
    { value: [{ ...event, agendaId: -1 }] },
    { value: [{ ...event, mediaStreamPath: 42 }] },
  ])('rejects malformed event data: %j', (raw) => {
    expect(() => validateCivicClerkEvents(raw, 'fixture')).toThrow(/CivicClerk|fixture/i);
  });
});

describe('Burton wall-clock query time', () => {
  // Fixed fake clock: 2026-12-08T01:30:00Z is 8:30 PM EST on Dec 7 in Burton, so UTC
  // has already rolled to Dec 8 while a 9:00 PM local meeting is still ahead.
  const clock = new Date('2026-12-08T01:30:00Z');
  const meetings = [
    { id: 1, startDateTime: '2026-12-07T21:00:00Z' },
    { id: 2, startDateTime: '2026-12-07T10:00:00Z' },
    { id: 3, startDateTime: '2026-12-09T19:00:00Z' },
  ];
  const upcoming = (nowIso: string) => meetings.filter((m) => m.startDateTime >= nowIso).map((m) => m.id);

  it('keeps a meeting later today visible when UTC has rolled to tomorrow', () => {
    expect(upcoming(clock.toISOString())).toEqual([3]); // the old UTC behaviour hides id 1
    expect(upcoming(detroitWallClockIso(clock))).toEqual([1, 3]);
  });

  it('formats EST (winter)', () => {
    expect(detroitWallClockIso(clock)).toBe('2026-12-07T20:30:00Z');
  });

  it('formats EDT (summer)', () => {
    expect(detroitWallClockIso(new Date('2026-07-20T23:15:30Z'))).toBe('2026-07-20T19:15:30Z');
  });

  it('formats midnight as 00, not 24', () => {
    expect(detroitWallClockIso(new Date('2026-12-07T05:00:00Z'))).toBe('2026-12-07T00:00:00Z');
  });

  it('returns the Burton calendar date', () => {
    expect(detroitDateIso(clock)).toBe('2026-12-07');
  });
});
