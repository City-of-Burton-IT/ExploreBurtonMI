import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ui, openReport, startReportPin, cancelReportPin, requestNearMe, syncViewFromHash,
} from '../src/lib/store.svelte';

beforeEach(() => {
  ui.view = 'guide';
  ui.mobileView = 'list';
  ui.nearMeNonce = 0;
  ui.report = { open: false, pinMode: false, lat: 42.99, lng: -83.62 };
});
afterEach(() => vi.unstubAllGlobals());

describe('map action navigation', () => {
  it('reveals both the map section and pane before report pin placement', () => {
    openReport();
    startReportPin();
    expect(ui.view).toBe('map');
    expect(ui.mobileView).toBe('map');
    expect(ui.report).toMatchObject({ open: false, pinMode: true, lat: 42.99, lng: -83.62 });
  });

  it('reveals the map pane before requesting Near me', () => {
    requestNearMe();
    expect(ui.view).toBe('map');
    expect(ui.mobileView).toBe('map');
    expect(ui.nearMeNonce).toBe(1);
  });

  it('cancels pin selection by reopening the existing report state', () => {
    startReportPin();
    cancelReportPin();
    expect(ui.report).toEqual({ open: true, pinMode: false, lat: 42.99, lng: -83.62 });
  });

  it('does not open a report when cancel is called outside pin mode', () => {
    cancelReportPin();
    expect(ui.report.open).toBe(false);
  });

  it('updates the full route even when consecutive hashes both select status', () => {
    const location = { hash: '#status?t=A&k=report' };
    vi.stubGlobal('window', { location });
    syncViewFromHash();
    expect(ui.view).toBe('status');
    expect(ui.routeHash).toBe('#status?t=A&k=report');
    location.hash = '#status?t=B&k=listing';
    syncViewFromHash();
    expect(ui.view).toBe('status');
    expect(ui.routeHash).toBe('#status?t=B&k=listing');
  });
});
