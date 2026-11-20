import { Link } from "@tanstack/react-router";
import {
  Activity,
  CalendarDays,
  CheckCircle2,
  CircleAlert,
  CircleHelp,
  ExternalLink,
  Mail,
  Undo2,
  Wrench,
} from "lucide-react";
import { toast } from "sonner";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { PageHeader } from "@/features/google/page-header";
import { cn } from "@/lib/utils";
import { useActivity, useUndo } from "./api";
import type { ActionEntry } from "./types";

const SERVER_ICON: Record<string, typeof Mail> = { gmail: Mail, calendar: CalendarDays, tasks: CheckCircle2 };

const OUTCOME = {
  succeeded: { icon: CheckCircle2, tone: "text-success", label: "Done" },
  failed: { icon: CircleAlert, tone: "text-danger", label: "Failed" },
  unknown: { icon: CircleHelp, tone: "text-warning", label: "Unconfirmed" },
} as const;

function links(detail: Record<string, unknown>) {
  const event = detail.event as { html_link?: string } | undefined;
  const out: { href: string; label: string }[] = [];
  if (typeof detail.gmail_link === "string") out.push({ href: detail.gmail_link, label: "Gmail" });
  if (event?.html_link) out.push({ href: event.html_link, label: "Calendar" });
  return out;
}

function Row({ entry }: { entry: ActionEntry }) {
  const undo = useUndo();
  const Icon = SERVER_ICON[entry.server] ?? Wrench;
  const outcome = OUTCOME[entry.outcome as keyof typeof OUTCOME] ?? OUTCOME.unknown;
  const Status = outcome.icon;
  return (
    <li className="flex items-start gap-3 px-6 py-3">
      <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-md bg-muted text-muted-foreground">
        <Icon className="size-4" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{entry.title}</p>
        <p className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
          <span className={cn("inline-flex items-center gap-1", outcome.tone)}>
            <Status className="size-3" /> {outcome.label}
          </span>
          <span>·</span>
          <span>{entry.approved ? "Approved by you" : "Automatic"}</span>
          <span>·</span>
          <code>
            {entry.server}.{entry.tool}
          </code>
          {typeof entry.detail.error === "string" && (
            <span className="text-danger">{entry.detail.error}</span>
          )}
        </p>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1 text-xs">
        <time dateTime={entry.created_at} className="text-muted-foreground">
          {new Date(entry.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
        </time>
        <span className="flex gap-2">
          {links(entry.detail).map((l) => (
            <a
              key={l.href}
              href={l.href}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-0.5 text-primary hover:underline"
            >
              {l.label} <ExternalLink className="size-3" />
            </a>
          ))}
          {entry.undoable && (
            <Button
              size="sm"
              variant="ghost"
              className="h-6 px-2 text-xs"
              disabled={undo.isPending}
              onClick={() =>
                undo.mutate(entry.id, {
                  onSuccess: () => toast.success("Undone"),
                  onError: (e) => toast.error(e instanceof Error ? e.message : "Undo failed"),
                })
              }
            >
              <Undo2 className="size-3" /> Undo
            </Button>
          )}
          {entry.conversation_id && (
            <Link
              to="/c/$conversationId"
              params={{ conversationId: entry.conversation_id }}
              className="text-muted-foreground hover:text-foreground"
            >
              Chat
            </Link>
          )}
        </span>
      </div>
    </li>
  );
}

export function ActivityPage() {
  const activity = useActivity();
  const items = activity.data ?? [];
  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Activity"
        description="Every change Meridian made in your Google account, newest first."
      />
      <div className="min-h-0 flex-1 overflow-y-auto">
        {activity.isLoading ? (
          <div className="grid h-40 place-items-center text-muted-foreground">
            <Spinner className="size-5" />
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={Activity}
            title="No activity yet"
            description="Emails sent, events booked and tasks created by Meridian are listed here."
          />
        ) : (
          <ul className="divide-y">
            {items.map((e) => (
              <Row key={e.id} entry={e} />
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
