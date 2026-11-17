import { ArrowLeft, Inbox, MailOpen, Search } from "lucide-react";
import { type FormEvent, useState } from "react";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { initials, longDate, shortDate } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useInbox, useThread } from "./api";
import { GoogleError } from "./google-error";
import { PageHeader } from "./page-header";
import type { MessageSummary, Person } from "./types";

const DEFAULT_QUERY = "in:inbox";
const FILTERS = [
  { label: "Inbox", q: "in:inbox" },
  { label: "Unread", q: "in:inbox is:unread" },
  { label: "Sent", q: "in:sent" },
];

const who = (p: Person) => p.name || p.email;

function Avatar({ person }: { person: Person }) {
  return (
    <span
      aria-hidden
      className="grid size-8 shrink-0 place-items-center rounded-full bg-primary-soft text-xs font-medium text-primary"
    >
      {initials(who(person))}
    </span>
  );
}

function MessageRow({
  message,
  active,
  onOpen,
}: {
  message: MessageSummary;
  active: boolean;
  onOpen: () => void;
}) {
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        aria-current={active || undefined}
        className={cn(
          "flex w-full gap-3 border-b px-4 py-3 text-left transition-colors hover:bg-muted/60",
          active && "bg-primary-soft hover:bg-primary-soft",
        )}
      >
        <Avatar person={message.sender} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span
              className={cn("truncate text-sm", message.unread ? "font-semibold" : "text-muted-foreground")}
            >
              {who(message.sender)}
            </span>
            {message.unread && (
              <span className="size-1.5 shrink-0 rounded-full bg-primary">
                <span className="sr-only">Unread</span>
              </span>
            )}
            <span className="ml-auto shrink-0 text-xs text-muted-foreground">{shortDate(message.date)}</span>
          </span>
          <span className={cn("block truncate text-sm", message.unread && "font-medium")}>
            {message.subject || "(no subject)"}
          </span>
          <span className="block truncate text-xs text-muted-foreground">{message.snippet}</span>
        </span>
      </button>
    </li>
  );
}

function ThreadReader({ threadId, onBack }: { threadId: string; onBack: () => void }) {
  const thread = useThread(threadId);
  if (thread.isLoading) {
    return (
      <div className="grid h-full place-items-center text-muted-foreground">
        <Spinner className="size-5" />
      </div>
    );
  }
  if (thread.error) return <GoogleError error={thread.error} onRetry={() => thread.refetch()} />;
  if (!thread.data) return null;
  return (
    <article className="mx-auto max-w-3xl px-6 py-5 animate-rise">
      <Button variant="ghost" size="sm" className="-ml-2 mb-2 lg:hidden" onClick={onBack}>
        <ArrowLeft /> Back
      </Button>
      <h2 className="mb-4 text-xl font-semibold tracking-tight">{thread.data.subject || "(no subject)"}</h2>
      <ol className="space-y-3">
        {thread.data.messages.map((m) => (
          <li key={m.id} className="rounded-lg border bg-surface p-4">
            <header className="mb-3 flex items-start gap-3">
              <Avatar person={m.sender} />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">
                  {who(m.sender)}{" "}
                  <span className="font-normal text-muted-foreground">&lt;{m.sender.email}&gt;</span>
                </p>
                {!!m.to?.length && (
                  <p className="truncate text-xs text-muted-foreground">to {m.to.map(who).join(", ")}</p>
                )}
              </div>
              <time className="shrink-0 text-xs text-muted-foreground" dateTime={m.date}>
                {longDate(m.date)}
              </time>
            </header>
            <div className="whitespace-pre-wrap break-words text-sm leading-relaxed">
              {m.body || m.snippet}
            </div>
          </li>
        ))}
      </ol>
    </article>
  );
}

export function InboxPage() {
  const [query, setQuery] = useState(DEFAULT_QUERY);
  const [draft, setDraft] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const inbox = useInbox(query);

  const search = (event: FormEvent) => {
    event.preventDefault();
    setQuery(draft.trim() || DEFAULT_QUERY);
    setOpen(null);
  };

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Inbox"
        description="Your Gmail, read through the same MCP server the agents use."
        actions={
          <form onSubmit={search} className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              aria-label="Search mail"
              placeholder="Search mail, e.g. from:dana newer_than:7d"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              className="w-72 pl-8"
            />
          </form>
        }
      />
      <div className="flex min-h-0 flex-1">
        <section
          aria-label="Messages"
          className={cn("flex w-full flex-col border-r lg:w-[400px] lg:shrink-0", open && "hidden lg:flex")}
        >
          <div className="flex gap-1 border-b px-3 py-2" role="tablist" aria-label="Folders">
            {FILTERS.map((f) => (
              <Button
                key={f.q}
                role="tab"
                aria-selected={query === f.q}
                size="sm"
                variant={query === f.q ? "secondary" : "ghost"}
                onClick={() => {
                  setQuery(f.q);
                  setDraft("");
                  setOpen(null);
                }}
              >
                {f.label}
              </Button>
            ))}
            {inbox.isFetching && <Spinner className="ml-auto size-4 self-center text-muted-foreground" />}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {inbox.isLoading ? (
              <ul aria-busy className="space-y-px">
                {Array.from({ length: 8 }, (_, i) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: static skeleton rows
                  <li key={i} className="h-[72px] animate-pulse border-b bg-muted/30" />
                ))}
              </ul>
            ) : inbox.error ? (
              <GoogleError error={inbox.error} onRetry={() => inbox.refetch()} />
            ) : inbox.data?.messages.length ? (
              <ul>
                {inbox.data.messages.map((m) => (
                  <MessageRow
                    key={m.id}
                    message={m}
                    active={open === m.thread_id}
                    onOpen={() => setOpen(m.thread_id)}
                  />
                ))}
              </ul>
            ) : (
              <EmptyState
                icon={Inbox}
                title="Nothing here"
                description={inbox.data?.note || "No messages matched."}
              />
            )}
          </div>
        </section>
        <section
          aria-label="Thread"
          className={cn("min-w-0 flex-1 overflow-y-auto", !open && "hidden lg:block")}
        >
          {open ? (
            <ThreadReader key={open} threadId={open} onBack={() => setOpen(null)} />
          ) : (
            <EmptyState
              icon={MailOpen}
              title="Pick a conversation"
              description="Select an email to read the whole thread."
            />
          )}
        </section>
      </div>
    </div>
  );
}
