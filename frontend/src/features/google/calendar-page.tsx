import { ChevronLeft, ChevronRight, Users, Video } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { Tooltip } from "@/components/ui/tooltip";
import { addDays, isoDay, startOfWeek, timeOf } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useEvents } from "./api";
import { allDayOn, layoutDay } from "./calendar-layout";
import { GoogleError } from "./google-error";
import { PageHeader } from "./page-header";
import type { CalendarEvent } from "./types";

const START_HOUR = 7;
const END_HOUR = 21;
const HOUR_PX = 56;

function EventBlock({
  event,
  style,
  compact,
}: {
  event: CalendarEvent;
  style: React.CSSProperties;
  compact: boolean;
}) {
  const others = (event.attendees ?? []).filter((a) => !a.is_self);
  const declined = event.attendees?.find((a) => a.is_self)?.response === "declined";
  return (
    <Tooltip
      label={`${event.title} · ${timeOf(event.start)}–${timeOf(event.end)}${others.length ? ` · with ${others.map((a) => a.name || a.email).join(", ")}` : ""}`}
    >
      <a
        href={event.html_link || undefined}
        target="_blank"
        rel="noreferrer"
        style={style}
        className={cn(
          "absolute overflow-hidden rounded-md border-l-2 border-primary bg-primary-soft px-1.5 text-xs leading-tight transition-colors hover:bg-primary/25",
          compact ? "py-0.5" : "py-1",
          declined && "border-muted-foreground bg-muted text-muted-foreground line-through",
        )}
      >
        {compact ? (
          <span className="block truncate">
            <span className="font-medium">{event.title}</span>{" "}
            <span className="text-muted-foreground">{timeOf(event.start)}</span>
          </span>
        ) : (
          <>
            <span className="block truncate font-medium">{event.title}</span>
            <span className="flex items-center gap-1 text-muted-foreground">
              {timeOf(event.start)}
              {event.meet_link && <Video className="size-3" aria-label="Has a Meet link" />}
              {others.length > 0 && <Users className="size-3" aria-label={`${others.length} guests`} />}
            </span>
          </>
        )}
      </a>
    </Tooltip>
  );
}

export function CalendarPage() {
  const [weekStart, setWeekStart] = useState(() => startOfWeek(new Date()));
  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(weekStart, i)), [weekStart]);
  const weekEnd = addDays(weekStart, 6);
  const events = useEvents(isoDay(weekStart), isoDay(weekEnd));
  const scroller = useRef<HTMLDivElement>(null);
  const today = isoDay(new Date());

  useEffect(() => {
    scroller.current?.scrollTo({ top: HOUR_PX * 1.5 });
  }, []);

  const range = `${weekStart.toLocaleDateString(undefined, { day: "numeric", month: "short" })} – ${weekEnd.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`;
  const list = events.data?.events ?? [];
  const hours = Array.from({ length: END_HOUR - START_HOUR }, (_, i) => START_HOUR + i);
  const hasAllDay = days.some((d) => allDayOn(list, d).length > 0);

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Calendar"
        description={
          events.data
            ? `Times in your browser's timezone · calendar timezone ${events.data.timezone}`
            : undefined
        }
        actions={
          <>
            {events.isFetching && <Spinner className="size-4 text-muted-foreground" />}
            <span className="text-sm font-medium tabular-nums">{range}</span>
            <Button
              variant="ghost"
              size="icon"
              aria-label="Previous week"
              onClick={() => setWeekStart((w) => addDays(w, -7))}
            >
              <ChevronLeft />
            </Button>
            <Button variant="secondary" size="sm" onClick={() => setWeekStart(startOfWeek(new Date()))}>
              Today
            </Button>
            <Button
              variant="ghost"
              size="icon"
              aria-label="Next week"
              onClick={() => setWeekStart((w) => addDays(w, 7))}
            >
              <ChevronRight />
            </Button>
          </>
        }
      />
      {events.error && !events.data ? (
        <GoogleError error={events.error} onRetry={() => events.refetch()} />
      ) : (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="grid grid-cols-[56px_repeat(7,minmax(0,1fr))] border-b">
            <div />
            {days.map((d) => (
              <div key={isoDay(d)} className="border-l px-2 py-2 text-center">
                <p className="text-xs uppercase tracking-wide text-muted-foreground">
                  {d.toLocaleDateString(undefined, { weekday: "short" })}
                </p>
                <p
                  className={cn(
                    "mx-auto mt-0.5 grid size-7 place-items-center rounded-full text-sm font-medium",
                    isoDay(d) === today && "bg-primary text-primary-foreground",
                  )}
                >
                  {d.getDate()}
                </p>
              </div>
            ))}
            {hasAllDay && (
              <>
                <div className="py-1 pr-2 text-right text-[10px] text-muted-foreground">all day</div>
                {days.map((d) => (
                  <div key={isoDay(d)} className="space-y-0.5 border-l p-1">
                    {allDayOn(list, d).map((e) => (
                      <p key={e.id} className="truncate rounded bg-warning-soft px-1.5 py-0.5 text-xs">
                        {e.title}
                      </p>
                    ))}
                  </div>
                ))}
              </>
            )}
          </div>
          <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto" aria-busy={events.isLoading}>
            <div
              className="relative grid grid-cols-[56px_repeat(7,minmax(0,1fr))]"
              style={{ height: hours.length * HOUR_PX }}
            >
              <div>
                {hours.map((h) => (
                  <div
                    key={h}
                    style={{ height: HOUR_PX }}
                    className="-translate-y-2 pr-2 text-right text-[11px] text-muted-foreground"
                  >
                    {h > START_HOUR &&
                      new Date(2000, 0, 1, h).toLocaleTimeString(undefined, { hour: "numeric" })}
                  </div>
                ))}
              </div>
              {days.map((d) => (
                <div
                  key={isoDay(d)}
                  className={cn("relative border-l", isoDay(d) === today && "bg-primary-soft/30")}
                  style={{
                    backgroundImage: "linear-gradient(to bottom, var(--border) 1px, transparent 1px)",
                    backgroundSize: `100% ${HOUR_PX}px`,
                  }}
                >
                  {layoutDay(list, d, START_HOUR, END_HOUR).map((p) => (
                    <EventBlock
                      key={p.event.id}
                      event={p.event}
                      compact={p.height < 45}
                      style={{
                        top: (p.top / 60) * HOUR_PX + 1,
                        height: Math.max((p.height / 60) * HOUR_PX - 2, 18),
                        left: `calc(${(p.column / p.columns) * 100}% + 2px)`,
                        width: `calc(${100 / p.columns}% - 4px)`,
                      }}
                    />
                  ))}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
