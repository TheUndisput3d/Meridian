import { Check, ChevronRight, X } from "lucide-react";
import { Spinner } from "@/components/ui/spinner";
import { cn } from "@/lib/utils";
import { agentLook, formatMs, toolLabel } from "./agents";
import type { TimelineEntry } from "./run-state";

function EntryRow({ entry }: { entry: TimelineEntry }) {
  const look = agentLook(entry.agent);
  const Icon = look.icon;
  return (
    <li className="flex gap-3 py-1.5 animate-rise">
      <span className={cn("mt-0.5 grid size-6 shrink-0 place-items-center rounded-md", look.tone)}>
        <Icon className="size-3.5" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-2">
          <span className="text-sm font-medium">{look.label}</span>
          {entry.goal && (
            <span className="truncate text-sm text-muted-foreground" title={entry.goal}>
              {entry.goal}
            </span>
          )}
        </div>
        {entry.tools.length > 0 && (
          <div className="mt-1 flex flex-wrap gap-1">
            {entry.tools.map((tool, i) => (
              <span
                // Tools can repeat within one delegation; their order is stable.
                // biome-ignore lint/suspicious/noArrayIndexKey: append-only list
                key={`${tool}-${i}`}
                className="rounded border bg-surface-raised px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground"
              >
                {toolLabel(tool)}
              </span>
            ))}
          </div>
        )}
        {entry.status === "failed" && entry.summary && (
          <p className="mt-1 text-xs text-danger">{entry.summary}</p>
        )}
      </div>
      <span className="flex shrink-0 items-center gap-1.5 pt-0.5 text-xs text-muted-foreground tabular-nums">
        {entry.status === "running" ? (
          <Spinner className="size-3.5" />
        ) : (
          <>
            {formatMs(entry.ms)}
            {entry.status === "ok" ? (
              <Check aria-label="Done" className="size-3.5 text-success" />
            ) : (
              <X aria-label="Failed" className="size-3.5 text-danger" />
            )}
          </>
        )}
      </span>
    </li>
  );
}

/** Who did what: one row per delegation, live while the run works, collapsible afterwards. */
export function AgentTimeline({
  entries,
  notes = [],
  live = false,
}: {
  entries: TimelineEntry[];
  notes?: string[];
  live?: boolean;
}) {
  if (entries.length === 0 && notes.length === 0) return null;
  const tools = entries.reduce((n, e) => n + e.tools.length, 0);
  const body = (
    <>
      {notes.map((note) => (
        <p key={note} className="pb-1 text-sm italic text-muted-foreground">
          {note}
        </p>
      ))}
      <ol aria-label="Agent activity">
        {entries.map((entry) => (
          <EntryRow key={entry.id} entry={entry} />
        ))}
      </ol>
    </>
  );
  if (live) {
    return <div className="rounded-lg border bg-surface px-3 py-2">{body}</div>;
  }
  if (entries.length === 0) return null;
  const agents = new Set(entries.map((e) => e.agent)).size;
  return (
    <details className="group rounded-lg border bg-surface">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-sm text-muted-foreground select-none hover:text-foreground">
        <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />
        <span className="flex -space-x-1">
          {[...new Set(entries.map((e) => e.agent))].map((agent) => {
            const look = agentLook(agent);
            const Icon = look.icon;
            return (
              <span
                key={agent}
                className={cn("grid size-5 place-items-center rounded-full ring-2 ring-surface", look.tone)}
              >
                <Icon className="size-3" />
              </span>
            );
          })}
        </span>
        Used {agents} {agents === 1 ? "agent" : "agents"}
        {tools > 0 && ` · ${tools} tool ${tools === 1 ? "call" : "calls"}`}
      </summary>
      <div className="border-t px-3 py-1.5">{body}</div>
    </details>
  );
}
