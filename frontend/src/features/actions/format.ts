/**
 * Event times in proposals are what the agent wrote: ISO local times in the owner's timezone, usually
 * without an offset. Show them as wall-clock times, exactly as they will be booked.
 */
export function wallClock(value: unknown): Date | null {
  if (typeof value !== "string" || !value) return null;
  const match = value.match(/^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/);
  if (!match) return null;
  const [, y, mo, d, h = "0", mi = "0"] = match;
  return new Date(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi));
}

export function formatRange(start: unknown, end: unknown): string {
  const s = wallClock(start);
  const e = wallClock(end);
  if (!s) return String(start ?? "");
  const day = s.toLocaleDateString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
  });
  const time = (d: Date) => d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  if (!e) return `${day}, ${time(s)}`;
  const sameDay = s.toDateString() === e.toDateString();
  const minutes = Math.round((e.getTime() - s.getTime()) / 60000);
  const length =
    minutes < 60
      ? `${minutes} min`
      : `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`;
  return sameDay ? `${day}, ${time(s)}–${time(e)} (${length})` : `${day}, ${time(s)} → ${e.toLocaleString()}`;
}

/** "a@b.c, d@e.f" ⇄ ["a@b.c", "d@e.f"] for editing recipient lists. */
export const splitAddresses = (text: string) =>
  text
    .split(/[,;\s]+/)
    .map((a) => a.trim())
    .filter(Boolean);

export const asList = (value: unknown): string[] => (Array.isArray(value) ? value.map(String) : []);
