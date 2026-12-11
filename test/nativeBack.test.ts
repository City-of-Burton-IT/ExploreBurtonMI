import { describe, it, expect, vi } from 'vitest';
import { backDecision, performBack } from '../src/lib/nativeBack';
import { ui, startReportPin, closeReport, isTopOverlay, registerOverlay } from '../src/lib/store.svelte';

describe('backDecision (Android hardware back priority chain)', () => {
  it('closes an open overlay first, above everything else', () => {
    expect(
      backDecision({ overlay: true, about: true, detail: true, view: 'finances' }),
    ).toBe('overlay');
  });

  it('closes the About dialog before the detail sheet or a view change', () => {
    expect(
      backDecision({ overlay: false, about: true, detail: true, view: 'guide' }),
    ).toBe('about');
  });

  it('closes the place detail sheet before changing view', () => {
    expect(
      backDecision({ overlay: false, about: false, detail: true, view: 'guide' }),
    ).toBe('detail');
  });

  it('returns to the map from a dashboard view', () => {
    expect(
      backDecision({ overlay: false, about: false, detail: false, view: 'finances' }),
    ).toBe('go-map');
  });

  it('returns to the map from the guide', () => {
    expect(
      backDecision({ overlay: false, about: false, detail: false, view: 'guide' }),
    ).toBe('go-map');
  });

  it('exits when on the map with nothing open (second Back from a dashboard)', () => {
    expect(
      backDecision({ overlay: false, about: false, detail: false, view: 'map' }),
    ).toBe('exit');
  });

  it('returns from pin placement before closing a selected place or exiting', () => {
    expect(backDecision({ overlay: false, about: false, reportPin: true, detail: true, view: 'map' }))
      .toBe('report-pin');
  });

  it('runs Back against the live store without clearing the report or its previous pin', () => {
    ui.aboutOpen = false;
    ui.selected = null;
    ui.report.lat = 42.99;
    ui.report.lng = -83.62;
    startReportPin();
    const exit = vi.fn();
    performBack(exit);
    expect(exit).not.toHaveBeenCalled();
    expect(ui.report).toMatchObject({ open: true, pinMode: false, lat: 42.99, lng: -83.62 });
    closeReport();
  });
});

describe('isTopOverlay', () => {
  it('identifies only the most-recently-registered overlay', () => {
    const first = () => {};
    const second = () => {};
    const unregFirst = registerOverlay(first);
    expect(isTopOverlay(first)).toBe(true);
    const unregSecond = registerOverlay(second);
    expect(isTopOverlay(first)).toBe(false);
    expect(isTopOverlay(second)).toBe(true);
    unregSecond();
    expect(isTopOverlay(first)).toBe(true);
    unregFirst();
    expect(isTopOverlay(first)).toBe(false);
  });
});
