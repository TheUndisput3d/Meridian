import { Copy, KeyRound } from "lucide-react";
import { type FormEvent, useId, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api/client";
import { useCreateToken, useRevokeToken, useTokens } from "./api";

export function claudeCodeCommand(url: string, token: string) {
  return `claude mcp add --transport http meridian ${url} --header "Authorization: Bearer ${token}"`;
}

function Copyable({ label, text }: { label: string; text: string }) {
  return (
    <div className="space-y-1">
      <span className="text-xs text-muted-foreground">{label}</span>
      <div className="flex items-start gap-2">
        <code className="min-w-0 flex-1 break-all rounded-md bg-muted px-2 py-1.5 text-xs">{text}</code>
        <Button
          size="sm"
          variant="ghost"
          aria-label={`Copy ${label.toLowerCase()}`}
          onClick={() => navigator.clipboard?.writeText(text).then(() => toast.success("Copied"))}
        >
          <Copy className="size-3.5" />
        </Button>
      </div>
    </div>
  );
}

/** Settings → Use Meridian from other apps: the external MCP endpoint and its access tokens. */
export function TokensSection() {
  const tokens = useTokens();
  const create = useCreateToken();
  const revoke = useRevokeToken();
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState<string | null>(null);
  const nameId = useId();
  const data = tokens.data;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate(name, {
      onSuccess: (created) => {
        setFresh(created.token);
        setName("");
      },
      onError: (error) => toast.error(error instanceof ApiError ? error.title : "Could not create the token"),
    });
  };

  return (
    <section aria-labelledby="tokens-heading" className="space-y-3">
      <div>
        <h2
          id="tokens-heading"
          className="text-xs font-medium uppercase tracking-wider text-muted-foreground"
        >
          Use Meridian from other apps
        </h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Claude Code, Claude Desktop and other MCP clients can search your mail, calendar, contacts, tasks,
          documents and memory. They get read-only tools only: sending and booking stay in Meridian, behind
          approval cards.
        </p>
      </div>
      {tokens.isLoading ? (
        <div className="h-24 animate-pulse rounded-xl border bg-muted/30" />
      ) : !data ? (
        <p className="text-sm text-danger">Could not load access tokens.</p>
      ) : !data.enabled ? (
        <p className="rounded-xl border bg-surface p-4 text-xs text-muted-foreground">
          Off. Set <code>EXTERNAL_MCP_ENABLED=true</code> in .env and restart to serve Meridian's tools at{" "}
          <code>{data.url}</code>.
        </p>
      ) : (
        <div className="space-y-3 rounded-xl border bg-surface p-4">
          <Copyable label="Endpoint" text={data.url} />
          {fresh && (
            <div className="space-y-2 rounded-md border border-warning/40 bg-warning-soft p-3">
              <p className="text-xs font-medium text-warning">
                Copy this token now: it won't be shown again.
              </p>
              <Copyable label="Token" text={fresh} />
              <Copyable label="Claude Code command" text={claudeCodeCommand(data.url, fresh)} />
            </div>
          )}
          {data.tokens.length > 0 && (
            <ul aria-label="Access tokens" className="divide-y">
              {data.tokens.map((t) => (
                <li key={t.id} className="flex items-center gap-2 py-2 text-sm">
                  <KeyRound className="size-4 text-muted-foreground" />
                  <span className="flex-1">
                    {t.name} <code className="text-xs text-muted-foreground">{t.hint}…</code>
                    <span className="block text-xs text-muted-foreground">
                      {t.last_used_at
                        ? `Last used ${new Date(t.last_used_at).toLocaleString()}`
                        : "Never used"}
                    </span>
                  </span>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`Revoke ${t.name}`}
                    onClick={() => revoke.mutate(t.id)}
                    disabled={revoke.isPending}
                  >
                    Revoke
                  </Button>
                </li>
              ))}
            </ul>
          )}
          <form onSubmit={submit} aria-label="Create an access token" className="flex items-end gap-2">
            <div className="flex-1 space-y-1.5">
              <Label htmlFor={nameId}>New token for</Label>
              <Input
                id={nameId}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Claude Code on my laptop"
              />
            </div>
            <Button type="submit" size="sm" disabled={!name.trim() || create.isPending}>
              Create token
            </Button>
          </form>
        </div>
      )}
    </section>
  );
}
