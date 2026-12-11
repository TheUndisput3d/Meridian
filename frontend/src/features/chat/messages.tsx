import { AlertTriangle, Check, Copy, Info, OctagonX, RotateCw } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { BrandMark } from "@/components/brand";
import { Button } from "@/components/ui/button";
import { ProposalCard } from "@/features/actions/proposal-card";
import type { Proposal } from "@/features/actions/types";
import { cn } from "@/lib/utils";
import { AgentTimeline } from "./agent-timeline";
import { AGENTS, formatMs } from "./agents";
import { Markdown } from "./markdown";
import { type RunState, timelineFromMeta } from "./run-state";
import type { ChatMessage, MessageMeta } from "./types";

export function UserMessage({ content }: { content: string }) {
  return (
    <div className="flex justify-end animate-rise">
      <div className="max-w-[85%] rounded-2xl rounded-br-md bg-primary-soft px-4 py-2.5 text-[15px] leading-relaxed whitespace-pre-wrap break-words">
        {content}
      </div>
    </div>
  );
}

/** Something that happened outside a turn, which the assistant's next message answers. */
export function EventNote({ content }: { content: string }) {
  return (
    <div className="flex items-start gap-2 rounded-lg border border-dashed px-3 py-2 text-sm text-muted-foreground animate-rise">
      <Info className="mt-0.5 size-4 shrink-0" />
      <p className="min-w-0 break-words">{content}</p>
    </div>
  );
}

function AssistantFrame({ children, label }: { children: React.ReactNode; label: string }) {
  return (
    <article aria-label={label} className="flex gap-3 animate-rise">
      <BrandMark className="mt-0.5 size-7 shrink-0" />
      <div className="min-w-0 flex-1 space-y-3">{children}</div>
    </article>
  );
}

function ErrorCallout({ error }: { error: { message: string; kind: string | null } }) {
  const hint: Record<string, string> = {
    budget: "Spending caps are set in .env (BUDGET_PER_RUN_USD, BUDGET_DAILY_USD, BUDGET_MONTHLY_USD).",
    model_unreachable: "Check that the model host is running, or switch modes.",
    timeout: "Try a narrower request, or a faster mode.",
  };
  return (
    <div
      role="alert"
      className="flex gap-2.5 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2.5 text-sm"
    >
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-danger" />
      <div>
        <p>{error.message}</p>
        {error.kind && hint[error.kind] && <p className="mt-1 text-muted-foreground">{hint[error.kind]}</p>}
      </div>
    </div>
  );
}

function formatTokens(n: number) {
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

export function formatCost(cost: string | undefined) {
  const value = Number(cost ?? 0);
  if (!value) return "free";
  return `$${value < 0.01 ? value.toFixed(4) : value.toFixed(2)}`;
}

function MessageFooter({ meta, content }: { meta: MessageMeta; content: string }) {
  const [copied, setCopied] = useState(false);
  const models = [...new Set(Object.values(meta.agents ?? {}).map((a) => a.model))];
  const breakdown = Object.entries(meta.agents ?? {})
    .map(
      ([agent, a]) =>
        `${AGENTS[agent]?.label ?? agent}: ${a.model} · ${a.calls} call${a.calls === 1 ? "" : "s"}`,
    )
    .join("\n");
  const usage = meta.usage;
  const copy = async () => {
    await navigator.clipboard.writeText(content);
    setCopied(true);
    toast.success("Copied");
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
      {content && (
        <Button variant="ghost" size="icon" className="-ml-2 size-7" aria-label="Copy answer" onClick={copy}>
          {copied ? <Check /> : <Copy />}
        </Button>
      )}
      {models.length > 0 && <span title={breakdown}>{models.join(" + ")}</span>}
      {usage && usage.model_calls > 0 && (
        <span title={`${usage.input_tokens} input · ${usage.output_tokens} output tokens`}>
          {formatTokens(usage.input_tokens)} in · {formatTokens(usage.output_tokens)} out
        </span>
      )}
      {usage && usage.model_calls > 0 && <span>{formatCost(usage.cost_usd)}</span>}
      {meta.duration_ms != null && <span>{formatMs(meta.duration_ms)}</span>}
    </div>
  );
}

function Proposals({ proposals }: { proposals: Proposal[] }) {
  if (proposals.length === 0) return null;
  return (
    <div className="space-y-3">
      {proposals.map((p) => (
        <ProposalCard key={p.id} proposal={p} />
      ))}
    </div>
  );
}

export function AssistantMessage({
  message,
  proposals = [],
  retry,
}: {
  message: ChatMessage;
  proposals?: Proposal[];
  /** Offered after a failed local answer: run the same message in a paid mode. */
  retry?: { label: string; onRetry: () => void; pending: boolean };
}) {
  const { meta, content } = message;
  return (
    <AssistantFrame label="Meridian">
      <AgentTimeline entries={timelineFromMeta(meta.timeline)} />
      {content && <Markdown>{content}</Markdown>}
      <Proposals proposals={proposals} />
      {meta.error && <ErrorCallout error={meta.error} />}
      {meta.cancelled && (
        <p className="flex items-center gap-1.5 text-sm text-muted-foreground">
          <OctagonX className="size-4" /> Stopped
        </p>
      )}
      {retry && (
        <Button variant="secondary" size="sm" onClick={retry.onRetry} disabled={retry.pending}>
          <RotateCw className="size-3.5" />
          Retry in {retry.label}
        </Button>
      )}
      <MessageFooter meta={meta} content={content} />
    </AssistantFrame>
  );
}

function Thinking({ label }: { label: string }) {
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground" aria-live="polite">
      <span className="flex gap-1">
        {[0, 150, 300].map((delay) => (
          <span
            key={delay}
            className="size-1.5 animate-pulse rounded-full bg-current"
            style={{ animationDelay: `${delay}ms` }}
          />
        ))}
      </span>
      {label}
    </p>
  );
}

/** The assistant turn that is being produced right now. */
export function LiveAssistantMessage({ run }: { run: RunState }) {
  const working = run.phase === "connecting" || run.phase === "running";
  const waiting = working && !run.answer;
  const thinkingLabel = run.mode ? `Working in ${run.mode.label}…` : "Starting…";
  return (
    <AssistantFrame label="Meridian (working)">
      <AgentTimeline entries={run.timeline} notes={run.notes} live />
      {run.retrying && working && (
        <p className="flex items-center gap-1.5 text-sm text-warning">
          <RotateCw className="size-3.5" /> Something went wrong; retrying…
        </p>
      )}
      {waiting && <Thinking label={thinkingLabel} />}
      {run.answer && <Markdown className={cn(working && "streaming")}>{run.answer}</Markdown>}
      <Proposals proposals={run.proposals} />
      {run.error && <ErrorCallout error={run.error} />}
      {run.phase === "cancelled" && (
        <p className="flex items-center gap-1.5 text-sm text-muted-foreground">
          <OctagonX className="size-4" /> Stopped
        </p>
      )}
    </AssistantFrame>
  );
}
