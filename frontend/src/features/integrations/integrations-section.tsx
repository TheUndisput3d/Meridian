import { Plug, RefreshCw, ShieldAlert, ShieldCheck, Trash2 } from "lucide-react";
import { type FormEvent, useId, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import {
  type Integration,
  type ToolInfo,
  useAddIntegration,
  useApproveIntegration,
  useIntegrations,
  useRefreshIntegration,
  useRemoveIntegration,
  useUpdateIntegration,
} from "./api";

const STATUS: Record<Integration["status"], { label: string; tone: string }> = {
  needs_review: { label: "Review its tools", tone: "bg-warning-soft text-warning" },
  approved: { label: "On", tone: "bg-success-soft text-success" },
  changed: { label: "Tools changed: off", tone: "bg-danger-soft text-danger" },
  disabled: { label: "Off", tone: "bg-muted text-muted-foreground" },
};

function message(error: unknown) {
  return error instanceof ApiError ? error.title : "Something went wrong";
}

function ToolRow({ tool }: { tool: ToolInfo }) {
  return (
    <li className="space-y-1 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <code className="text-xs font-semibold">{tool.name}</code>
        {tool.read_only ? (
          <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">read-only</span>
        ) : null}
        <span
          className={cn(
            "rounded px-1.5 py-0.5 text-[11px]",
            tool.needs_approval ? "bg-warning-soft text-warning" : "bg-success-soft text-success",
          )}
        >
          {tool.needs_approval ? "asks you first" : "runs automatically"}
        </span>
      </div>
      {/* Shown in full: this is what the agents will read. */}
      <p className="whitespace-pre-wrap text-xs text-muted-foreground">
        {tool.description || "No description."}
      </p>
    </li>
  );
}

function IntegrationCard({ integration }: { integration: Integration }) {
  const approve = useApproveIntegration();
  const refresh = useRefreshIntegration();
  const update = useUpdateIntegration();
  const remove = useRemoveIntegration();
  const [confirmRemove, setConfirmRemove] = useState(false);
  const status = STATUS[integration.status];
  const reviewable =
    (integration.status === "needs_review" || integration.status === "changed") &&
    !!integration.fingerprint &&
    !integration.last_error;
  const fail = { onError: (error: unknown) => toast.error(message(error)) };

  return (
    <article aria-label={integration.title} className="rounded-xl border bg-surface">
      <header className="flex items-start gap-3 border-b px-4 py-3">
        <span className="grid size-8 place-items-center rounded-md bg-primary-soft text-primary">
          <Plug className="size-4" />
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-sm font-semibold">{integration.title}</h3>
          <p className="truncate text-xs text-muted-foreground">
            {integration.url}
            {integration.has_token ? " · with token" : ""}
          </p>
        </div>
        <span className={cn("rounded-full px-2 py-0.5 text-xs font-medium", status.tone)}>
          {status.label}
        </span>
      </header>

      <div className="space-y-3 px-4 py-3">
        {integration.last_error && (
          <p className="flex gap-2 rounded-md bg-danger-soft p-2.5 text-xs text-danger">
            <ShieldAlert className="size-4 shrink-0" />
            {integration.last_error}
          </p>
        )}
        {reviewable && (
          <p className="rounded-md bg-warning-soft p-2.5 text-xs text-warning">
            Read what each tool says before approving: agents will follow these descriptions. If the server
            changes them later, it is switched off until you review it again.
          </p>
        )}
        {integration.tools.length > 0 && (
          <ul aria-label={`Tools of ${integration.title}`} className="divide-y">
            {integration.tools.map((tool) => (
              <ToolRow key={tool.name} tool={tool} />
            ))}
          </ul>
        )}

        <div className="flex flex-wrap items-center gap-2">
          {reviewable && (
            <Button
              size="sm"
              onClick={() =>
                approve.mutate({ id: integration.id, fingerprint: integration.fingerprint }, fail)
              }
              disabled={approve.isPending}
            >
              <ShieldCheck className="size-3.5" />
              Approve these {integration.tools.length} tools
            </Button>
          )}
          <Button
            size="sm"
            variant="secondary"
            onClick={() => refresh.mutate(integration.id, fail)}
            disabled={refresh.isPending}
          >
            <RefreshCw className="size-3.5" />
            Check again
          </Button>
          {integration.status !== "needs_review" && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => update.mutate({ id: integration.id, enabled: !integration.enabled }, fail)}
            >
              {integration.enabled ? "Turn off" : "Turn on"}
            </Button>
          )}
          <label className="ml-auto flex items-center gap-1.5 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={integration.trust === "trusted"}
              onChange={(e) =>
                update.mutate({ id: integration.id, trust: e.target.checked ? "trusted" : "untrusted" }, fail)
              }
            />
            Trust its annotations
          </label>
          {confirmRemove ? (
            <Button size="sm" variant="danger" onClick={() => remove.mutate(integration.id, fail)}>
              Remove for good
            </Button>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              aria-label={`Remove ${integration.title}`}
              onClick={() => setConfirmRemove(true)}
            >
              <Trash2 className="size-3.5" />
            </Button>
          )}
        </div>
      </div>
    </article>
  );
}

function AddForm() {
  const add = useAddIntegration();
  const [title, setTitle] = useState("");
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const ids = { title: useId(), url: useId(), token: useId() };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    add.mutate(
      { title, url, token: token || undefined, trust: "untrusted" },
      {
        onSuccess: () => {
          setTitle("");
          setUrl("");
          setToken("");
        },
        onError: (error) => toast.error(message(error)),
      },
    );
  };

  return (
    <form
      onSubmit={submit}
      aria-label="Add an MCP server"
      className="space-y-3 rounded-xl border bg-surface p-4"
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={ids.title}>Name</Label>
          <Input
            id={ids.title}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Notion"
            required
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={ids.url}>Streamable HTTP URL</Label>
          <Input
            id={ids.url}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://example.com/mcp"
            required
          />
        </div>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={ids.token}>Bearer token (optional)</Label>
        <Input
          id={ids.token}
          type="password"
          autoComplete="off"
          value={token}
          onChange={(e) => setToken(e.target.value)}
        />
        <p className="text-xs text-muted-foreground">Stored encrypted; only sent to this server.</p>
      </div>
      <Button type="submit" size="sm" disabled={add.isPending || !title || !url}>
        {add.isPending ? "Connecting…" : "Connect and list its tools"}
      </Button>
    </form>
  );
}

/** Settings → Your MCP servers: bring-your-own tools for the Integrations agent. */
export function IntegrationsSection() {
  const integrations = useIntegrations();
  return (
    <section aria-labelledby="integrations-heading" className="space-y-3">
      <div>
        <h2
          id="integrations-heading"
          className="text-xs font-medium uppercase tracking-wider text-muted-foreground"
        >
          Your MCP servers
        </h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Give the Integrations agent tools from any MCP server you run or use (Notion, GitHub, a home
          server). Anything that isn't read-only asks you first, unless you trust the server. Servers never
          see your Google account.
        </p>
      </div>
      {integrations.isLoading ? (
        <div className="h-24 animate-pulse rounded-xl border bg-muted/30" />
      ) : (
        (integrations.data ?? []).map((i) => <IntegrationCard key={i.id} integration={i} />)
      )}
      <AddForm />
    </section>
  );
}
