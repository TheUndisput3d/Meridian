import { describe, expect, it } from "vitest";
import { allDayOn, layoutDay } from "./calendar-layout";
import type { CalendarEvent } from "./types";

const day = new Date(2026, 11, 9);
const at = (h: number, m = 0) => new Date(2026, 11, 9, h, m).toISOString();
const ev = (id: string, start: string, end: string, extra: Partial<CalendarEvent> = {}): CalendarEvent => ({
  id,
  title: id,
  start,
  end,
  ...extra,
});

describe("layoutDay", () => {
  it("places events by minutes from the start hour", () => {
    const [placed] = layoutDay([ev("a", at(9, 30), at(10, 30))], day, 7, 21);
    expect(placed).toMatchObject({ top: 150, height: 60, column: 0, columns: 1 });
  });

  it("puts overlapping events side by side and reuses free columns", () => {
    const placed = layoutDay(
      [
        ev("a", at(9), at(11)),
        ev("b", at(9, 30), at(10)),
        ev("c", at(10, 15), at(10, 45)),
        ev("d", at(12), at(13)),
      ],
      day,
      7,
      21,
    );
    const byId = Object.fromEntries(placed.map((p) => [p.event.id, p]));
    expect(byId.a).toMatchObject({ column: 0, columns: 2 });
    expect(byId.b).toMatchObject({ column: 1, columns: 2 });
    expect(byId.c).toMatchObject({ column: 1, columns: 2 });
    expect(byId.d).toMatchObject({ column: 0, columns: 1 });
  });

  it("clips to the visible hours and gives tiny events a minimum height", () => {
    const placed = layoutDay([ev("early", at(6), at(8)), ev("blip", at(12), at(12))], day, 7, 21);
    expect(placed.find((p) => p.event.id === "early")).toMatchObject({ top: 0, height: 60 });
    expect(placed.find((p) => p.event.id === "blip")?.height).toBe(15);
  });

  it("ignores all-day events and events on other days", () => {
    const other = new Date(2026, 11, 10, 9).toISOString();
    const otherEnd = new Date(2026, 11, 10, 10).toISOString();
    const placed = layoutDay(
      [ev("allday", "2026-12-09", "2026-12-10", { all_day: true }), ev("tomorrow", other, otherEnd)],
      day,
      7,
      21,
    );
    expect(placed).toEqual([]);
  });
});

describe("allDayOn", () => {
  it("treats the end date as exclusive", () => {
    const trip = ev("trip", "2026-12-08T00:00:00+00:00", "2026-12-10T00:00:00+00:00", { all_day: true });
    expect(allDayOn([trip], new Date(2026, 11, 9))).toHaveLength(1);
    expect(allDayOn([trip], new Date(2026, 11, 10))).toHaveLength(0);
  });
});
