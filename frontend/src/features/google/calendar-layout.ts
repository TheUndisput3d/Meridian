import type { CalendarEvent } from "./types";

export type Placed = { event: CalendarEvent; top: number; height: number; column: number; columns: number };

const minutesOf = (d: Date) => d.getHours() * 60 + d.getMinutes();

/**
 * Lay out one day's timed events: minutes from `dayStartHour`, and side-by-side columns for overlaps.
 * Events are clipped to the day (an event from 23:00 to 01:00 shows until midnight).
 */
export function layoutDay(
  events: CalendarEvent[],
  day: Date,
  dayStartHour: number,
  dayEndHour: number,
): Placed[] {
  const dayStart = new Date(day.getFullYear(), day.getMonth(), day.getDate());
  const dayEnd = new Date(dayStart);
  dayEnd.setDate(dayEnd.getDate() + 1);
  const items = events
    .filter(
      (e) =>
        !e.all_day &&
        new Date(e.start).getTime() < dayEnd.getTime() &&
        new Date(e.end).getTime() > dayStart.getTime(),
    )
    .map((event) => {
      const start = new Date(Math.max(new Date(event.start).getTime(), dayStart.getTime()));
      const end = new Date(Math.min(new Date(event.end).getTime(), dayEnd.getTime()));
      const startMin = start.getTime() === dayStart.getTime() ? 0 : minutesOf(start);
      const endMin = end.getTime() === dayEnd.getTime() ? 24 * 60 : minutesOf(end);
      return { event, startMin, endMin: Math.max(endMin, startMin + 15) };
    })
    .filter((i) => i.endMin > dayStartHour * 60 && i.startMin < dayEndHour * 60)
    .sort((a, b) => a.startMin - b.startMin || b.endMin - a.endMin);

  const placed: Placed[] = [];
  let cluster: { item: (typeof items)[number]; column: number }[] = [];
  let clusterEnd = -1;
  const flush = () => {
    const columns = Math.max(1, ...cluster.map((c) => c.column + 1));
    for (const { item, column } of cluster) {
      const top = Math.max(item.startMin, dayStartHour * 60) - dayStartHour * 60;
      const bottom = Math.min(item.endMin, dayEndHour * 60) - dayStartHour * 60;
      placed.push({ event: item.event, top, height: bottom - top, column, columns });
    }
    cluster = [];
  };
  for (const item of items) {
    if (item.startMin >= clusterEnd) flush();
    const taken = new Set(cluster.filter((c) => c.item.endMin > item.startMin).map((c) => c.column));
    let column = 0;
    while (taken.has(column)) column++;
    cluster.push({ item, column });
    clusterEnd = Math.max(clusterEnd, item.endMin);
  }
  flush();
  return placed;
}

/** All-day events that cover `day` (Google's all-day end date is exclusive). */
export function allDayOn(events: CalendarEvent[], day: Date): CalendarEvent[] {
  const start = new Date(day.getFullYear(), day.getMonth(), day.getDate()).getTime();
  return events.filter((e) => {
    if (!e.all_day) return false;
    const s = new Date(e.start.slice(0, 10) + "T00:00:00").getTime();
    const en = new Date(e.end.slice(0, 10) + "T00:00:00").getTime();
    return s <= start && start < en;
  });
}
