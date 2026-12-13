import {
  CalendarClock,
  CalendarPlus,
  CalendarX,
  CheckCircle2,
  CircleAlert,
  ClipboardCheck,
  ExternalLink,
  Mail,
  MailCheck,
  Pencil,
  RotateCw,
  ShieldAlert,
  Trash2,
  Video,
  Wrench,
  X,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import { useApprove, useEdit, useProposal, useReject, useRetry } from "./api";
import { asList, formatRange, splitAddresses, wallClock } from "./format";
import type { Proposal, ProposalStatus, ReviewFlag } from "./types";

/** What the reviewer noticed. Only information: approving stays the owner's call. */
export function ReviewNotes({ flags, edited }: { flags: ReviewFlag[]; edited: boolean }) {
  if (flags.length === 0) return null;
  const warn = flags.some((f) => f.level === "warn");
  return (
    <section
      aria-label="Reviewer notes"
      className={cn(
        "rounded-md p-2.5 text-xs",
        warn ? "bg-warning-soft text-warning" : "bg-muted text-muted-foreground",
      )}
    >
      <p className="mb-1 flex items-center gap-1.5 font-medium">
        <ClipboardCheck className="size-3.5" />
        {edited ? "Reviewer notes on Meridian's draft" : "Reviewer notes"}
      </p>
      <ul className="space-y-0.5">
        {flags.map((f) => (
          <li key={`${f.by}:${f.text}`} className="flex gap-1.5">
            <span aria-hidden>{f.level === "warn" ? "!" : "·"}</span>
            <span>
              {f.text}
              {f.by === "reviewer" && <span className="opacity-70"> (reviewer model)</span>}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

type Kind = { icon: typeof Mail; label: string; verb: string; done: string };

const KINDS: Record<string, Kind> = {
  email: { icon: Mail, label: "Email", verb: "Send", done: "Sent" },
  event: { icon: CalendarPlus, label: "New event", verb: "Book", done: "Booked" },
  event_update: { icon: CalendarClock, label: "Change event", verb: "Update", done: "Updated" },
  event_cancel: { icon: CalendarX, label: "Cancel event", verb: "Cancel event", done: "Cancelled" },
  task_delete: { icon: Trash2, label: "Delete task", verb: "Delete", done: "Deleted" },
};
const GENERIC: Kind = { icon: Wrench, label: "Action", verb: "Confirm", done: "Done" };

const STATUS: Record<ProposalStatus, { label: string; tone: string }> = {
  pending: { label: "Needs your approval", tone: "bg-warning-soft text-warning" },
  approved: { label: "Starting…", tone: "bg-primary-soft text-primary" },
  executing: { label: "Working…", tone: "bg-primary-soft text-primary" },
  succeeded: { label: "Done", tone: "bg-success-soft text-success" },
  failed: { label: "Failed", tone: "bg-danger-soft text-danger" },
  unknown: { label: "Checking…", tone: "bg-warning-soft text-warning" },
  rejected: { label: "Dismissed", tone: "bg-muted text-muted-foreground" },
  replaced: { label: "Replaced by a newer version", tone: "bg-muted text-muted-foreground" },
  expired: { label: "Expired", tone: "bg-muted text-muted-foreground" },
};

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[72px_1fr] items-baseline gap-2 text-sm">
      <span className="text-xs text-muted-foreground">{label}</span>
      <div className="min-w-0 break-words">{children}</div>
    </div>
  );
}

function Chips({ items }: { items: string[] }) {
  return (
    <span className="flex flex-wrap gap-1">
      {items.map((a) => (
        <span key={a} className="rounded-full bg-muted px-2 py-0.5 text-xs">
          {a}
        </span>
      ))}
    </span>
  );
}

function errorText(error: unknown) {
  if (error instanceof ApiError) return error.detail ?? error.title;
  return error instanceof Error ? error.message : "Something went wrong";
}

// --- previews -------------------------------------------------------------------------------

function EmailPreview({ args, awaitReply }: { args: Record<string, unknown>; awaitReply?: boolean }) {
  return (
    <div className="space-y-2">
      <Field label="To">
        <Chips items={asList(args.to)} />
      </Field>
      {asList(args.cc).length > 0 && (
        <Field label="Cc">
          <Chips items={asList(args.cc)} />
        </Field>
      )}
      <Field label="Subject">
        <span className="font-medium">{String(args.subject ?? "")}</span>
      </Field>
      {args.reply_to_thread_id ? (
        <Field label="Thread">
          <span className="text-muted-foreground">Reply in the existing conversation</span>
        </Field>
      ) : null}
      <div className="whitespace-pre-wrap rounded-md border bg-background/60 p-3 text-sm leading-relaxed">
        {String(args.body ?? "")}
      </div>
      {awaitReply && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <MailCheck className="size-3.5" /> Meridian will watch for the reply and tell you when it arrives.
        </p>
      )}
    </div>
  );
}

type EventLike = { title?: string; start?: string; end?: string; attendees?: { email: string }[] };

function currentEvent(context: Record<string, unknown>): EventLike | undefined {
  const lookup = context.event as { events?: EventLike[] } | undefined;
  return lookup?.events?.[0];
}

type SlotOption = { start: string; end: string };

function SlotPicker({ proposal, onPick }: { proposal: Proposal; onPick?: (slot: SlotOption) => void }) {
  const slots = (proposal.context.slots as SlotOption[] | undefined) ?? [];
  if (slots.length < 2) return null;
  const current = wallClock(proposal.arguments.start)?.getTime();
  return (
    <Field label="Other times">
      <span className="flex flex-wrap gap-1.5">
        {slots.map((slot) => {
          const selected = wallClock(slot.start)?.getTime() === current;
          return (
            <button
              key={slot.start}
              type="button"
              aria-pressed={selected}
              disabled={!onPick || selected}
              onClick={() => onPick?.(slot)}
              className={cn(
                "rounded-full border px-2.5 py-0.5 text-xs transition-colors",
                selected ? "border-primary bg-primary-soft text-foreground" : "hover:bg-muted",
                !onPick && !selected && "opacity-60",
              )}
            >
              {formatRange(slot.start, slot.end).replace(/ \(.*\)$/, "")}
            </button>
          );
        })}
      </span>
    </Field>
  );
}

function EventPreview({ proposal, onPick }: { proposal: Proposal; onPick?: (slot: SlotOption) => void }) {
  const args = proposal.arguments;
  const before = currentEvent(proposal.context);
  if (proposal.kind === "event_cancel") {
    return (
      <div className="space-y-2">
        <Field label="Event">
          <span className="font-medium">{before?.title ?? String(args.event_id)}</span>
        </Field>
        {before && <Field label="When">{formatRange(before.start, before.end)}</Field>}
        {before?.attendees?.length ? <Field label="Guests">{before.attendees.length} people</Field> : null}
        <Field label="Guests">{args.notify_guests === false ? "Not notified" : "Will be notified"}</Field>
      </div>
    );
  }
  if (proposal.kind === "event_update") {
    return (
      <div className="space-y-2">
        <Field label="Event">
          <span className="font-medium">
            {(args.title as string) || before?.title || String(args.event_id)}
          </span>
        </Field>
        {args.start ? (
          <Field label="When">
            <span className="block text-muted-foreground line-through">
              {before ? formatRange(before.start, before.end) : "current time"}
            </span>
            <span className="block font-medium">{formatRange(args.start, args.end)}</span>
          </Field>
        ) : null}
        {args.location ? <Field label="Where">{String(args.location)}</Field> : null}
        <Field label="Guests">{args.notify_guests === false ? "Not notified" : "Will be notified"}</Field>
      </div>
    );
  }
  const reply = proposal.context.reply as
    | { from?: { name?: string; email?: string }; snippet?: string }
    | undefined;
  return (
    <div className="space-y-2">
      {reply?.snippet && (
        <blockquote className="border-l-2 pl-3 text-sm text-muted-foreground">
          <span className="font-medium text-foreground">{reply.from?.name || reply.from?.email}</span>{" "}
          replied: “{reply.snippet}”
        </blockquote>
      )}
      <Field label="Title">
        <span className="font-medium">{String(args.title ?? "")}</span>
      </Field>
      <Field label="When">{formatRange(args.start, args.end)}</Field>
      <SlotPicker proposal={proposal} onPick={onPick} />
      {asList(args.attendees).length > 0 && (
        <Field label="Guests">
          <Chips items={asList(args.attendees)} />
        </Field>
      )}
      {args.location ? <Field label="Where">{String(args.location)}</Field> : null}
      {args.add_meet !== false && (
        <Field label="Video">
          <span className="inline-flex items-center gap-1.5">
            <Video className="size-3.5" /> Google Meet link
          </span>
        </Field>
      )}
      {args.description ? (
        <p className="whitespace-pre-wrap text-sm text-muted-foreground">{String(args.description)}</p>
      ) : null}
    </div>
  );
}

// --- editing --------------------------------------------------------------------------------

const EDITABLE: Record<
  string,
  { key: string; label: string; type: "addresses" | "text" | "long" | "datetime" }[]
> = {
  email: [
    { key: "to", label: "To", type: "addresses" },
    { key: "cc", label: "Cc", type: "addresses" },
    { key: "subject", label: "Subject", type: "text" },
    { key: "body", label: "Message", type: "long" },
  ],
  event: [
    { key: "title", label: "Title", type: "text" },
    { key: "start", label: "Starts", type: "datetime" },
    { key: "end", label: "Ends", type: "datetime" },
    { key: "attendees", label: "Guests", type: "addresses" },
  ],
  event_update: [
    { key: "start", label: "Starts", type: "datetime" },
    { key: "end", label: "Ends", type: "datetime" },
  ],
};

function Editor({ proposal, onDone }: { proposal: Proposal; onDone: () => void }) {
  const fields = EDITABLE[proposal.kind] ?? [];
  const edit = useEdit();
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      fields.map((f) => {
        const v = proposal.arguments[f.key];
        if (f.type === "addresses") return [f.key, asList(v).join(", ")];
        if (f.type === "datetime") return [f.key, typeof v === "string" ? v.slice(0, 16) : ""];
        return [f.key, v == null ? "" : String(v)];
      }),
    ),
  );
  const save = () => {
    const changes: Record<string, unknown> = {};
    for (const f of fields) {
      const raw = values[f.key] ?? "";
      const value = f.type === "addresses" ? splitAddresses(raw) : raw;
      const before = proposal.arguments[f.key];
      if (f.type === "addresses" && before == null && (value as string[]).length === 0) continue;
      if (JSON.stringify(value) !== JSON.stringify(f.type === "addresses" ? asList(before) : (before ?? "")))
        changes[f.key] = value;
    }
    if (Object.keys(changes).length === 0) return onDone();
    edit.mutate(
      { proposal, vars: changes },
      { onSuccess: onDone, onError: (e) => toast.error(errorText(e)) },
    );
  };
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
    >
      {fields.map((f) => {
        const id = `${proposal.id}-${f.key}`;
        const common = {
          id,
          value: values[f.key] ?? "",
          onChange: (e: { target: { value: string } }) =>
            setValues((v) => ({ ...v, [f.key]: e.target.value })),
        };
        return (
          <div key={f.key} className="space-y-1">
            <label htmlFor={id} className="text-xs text-muted-foreground">
              {f.label}
            </label>
            {f.type === "long" ? (
              <Textarea rows={6} {...common} />
            ) : (
              <Input
                type={f.type === "datetime" ? "datetime-local" : "text"}
                placeholder={f.type === "addresses" ? "name@example.com, …" : undefined}
                {...common}
              />
            )}
          </div>
        );
      })}
      <div className="flex gap-2">
        <Button size="sm" type="submit" disabled={edit.isPending}>
          {edit.isPending && <Spinner />} Save changes
        </Button>
        <Button size="sm" type="button" variant="ghost" onClick={onDone}>
          Discard
        </Button>
      </div>
    </form>
  );
}

// --- outcome --------------------------------------------------------------------------------

function Outcome({ proposal, kind }: { proposal: Proposal; kind: Kind }) {
  const retry = useRetry();
  const result = proposal.result ?? {};
  const event = result.event as { html_link?: string; meet_link?: string } | undefined;
  if (proposal.status === "succeeded") {
    const already = result.status === "already_sent" || result.status === "already_created";
    return (
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="inline-flex items-center gap-1.5 font-medium text-success">
          <CheckCircle2 className="size-4" /> {kind.done}
          {already && (
            <span className="font-normal text-muted-foreground">(it had already gone through)</span>
          )}
        </span>
        {typeof result.gmail_link === "string" && (
          <a
            className="inline-flex items-center gap-1 text-primary hover:underline"
            href={result.gmail_link}
            target="_blank"
            rel="noreferrer"
          >
            Open in Gmail <ExternalLink className="size-3" />
          </a>
        )}
        {event?.html_link && (
          <a
            className="inline-flex items-center gap-1 text-primary hover:underline"
            href={event.html_link}
            target="_blank"
            rel="noreferrer"
          >
            Open in Calendar <ExternalLink className="size-3" />
          </a>
        )}
        {event?.meet_link && (
          <a
            className="inline-flex items-center gap-1 text-primary hover:underline"
            href={event.meet_link}
            target="_blank"
            rel="noreferrer"
          >
            Meet link <Video className="size-3" />
          </a>
        )}
      </div>
    );
  }
  if (proposal.status === "failed" || proposal.status === "unknown") {
    const unknown = proposal.status === "unknown";
    return (
      <div className="space-y-2 text-sm">
        <p className={cn("flex gap-1.5", unknown ? "text-warning" : "text-danger")}>
          <CircleAlert className="mt-0.5 size-4 shrink-0" />
          {unknown
            ? "Couldn't confirm it went through. Meridian checks again automatically and will never do it twice."
            : proposal.error || "It didn't go through."}
        </p>
        <Button
          size="sm"
          variant="secondary"
          disabled={retry.isPending}
          onClick={() =>
            retry.mutate({ proposal, vars: undefined }, { onError: (e) => toast.error(errorText(e)) })
          }
        >
          <RotateCw /> Try again
        </Button>
      </div>
    );
  }
  if (proposal.status === "approved" || proposal.status === "executing") {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Spinner /> {kind.verb === "Send" ? "Sending…" : "Working…"}
      </p>
    );
  }
  return null;
}

// --- card -----------------------------------------------------------------------------------

export function ProposalCard({ proposal: initial }: { proposal: Proposal }) {
  const { data: proposal } = useProposal(initial);
  const [editing, setEditing] = useState(false);
  const approve = useApprove();
  const reject = useReject();
  const edit = useEdit();
  const pickSlot = (slot: SlotOption) =>
    edit.mutate(
      { proposal, vars: { start: slot.start.slice(0, 16), end: slot.end.slice(0, 16) } },
      { onError: (e) => toast.error(errorText(e)) },
    );
  const kind = KINDS[proposal.kind] ?? GENERIC;
  const Icon = kind.icon;
  const status = STATUS[proposal.status];
  const pending = proposal.status === "pending";
  const canEdit = pending && proposal.kind in EDITABLE;
  const isEmail = proposal.kind === "email";

  return (
    <section
      aria-label={proposal.title}
      className={cn(
        "overflow-hidden rounded-xl border bg-surface shadow-sm animate-rise",
        pending && "border-warning/40",
      )}
    >
      <header className="flex items-center gap-2.5 border-b px-4 py-2.5">
        <span className="grid size-7 place-items-center rounded-md bg-primary-soft text-primary">
          <Icon className="size-4" />
        </span>
        <span className="text-sm font-medium">{kind.label}</span>
        <span className={cn("ml-auto rounded-full px-2 py-0.5 text-xs font-medium", status.tone)}>
          {status.label}
        </span>
      </header>

      <div className="space-y-3 p-4">
        {proposal.untrusted_origin && pending && (
          <p className="flex gap-2 rounded-md bg-warning-soft p-2.5 text-xs text-warning">
            <ShieldAlert className="size-4 shrink-0" />
            <span>
              {proposal.origin_note} Content written by others can try to trick assistants; check the
              recipients and wording before you approve.
            </span>
          </p>
        )}
        {pending && <ReviewNotes flags={proposal.review ?? []} edited={proposal.version > 1} />}
        {editing ? (
          <Editor proposal={proposal} onDone={() => setEditing(false)} />
        ) : isEmail ? (
          <EmailPreview args={proposal.arguments} awaitReply={proposal.context.await_reply === true} />
        ) : proposal.server === "calendar" ? (
          <EventPreview proposal={proposal} onPick={pending && !edit.isPending ? pickSlot : undefined} />
        ) : (
          <pre className="overflow-x-auto rounded-md bg-muted p-3 text-xs">
            {JSON.stringify(proposal.arguments, null, 2)}
          </pre>
        )}
        <Outcome proposal={proposal} kind={kind} />
      </div>

      {pending && !editing && (
        <footer className="flex flex-wrap items-center gap-2 border-t bg-surface-raised/50 px-4 py-2.5">
          <Button
            size="sm"
            disabled={approve.isPending}
            onClick={() =>
              approve.mutate({ proposal, vars: undefined }, { onError: (e) => toast.error(errorText(e)) })
            }
          >
            {approve.isPending ? <Spinner /> : <CheckCircle2 />} {kind.verb}
          </Button>
          {canEdit && (
            <Button size="sm" variant="secondary" onClick={() => setEditing(true)}>
              <Pencil /> Edit
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            className="ml-auto"
            disabled={reject.isPending}
            onClick={() =>
              reject.mutate({ proposal, vars: undefined }, { onError: (e) => toast.error(errorText(e)) })
            }
          >
            <X /> Dismiss
          </Button>
        </footer>
      )}
    </section>
  );
}
