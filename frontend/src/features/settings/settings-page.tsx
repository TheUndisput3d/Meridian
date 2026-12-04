import { CheckCircle2, CircleAlert, ExternalLink, FlaskConical, Mail, PlugZap } from "lucide-react";
import { useEffect } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { useConnectGoogle, useDisconnectGoogle, useGoogleStatus } from "@/features/google/api";
import { PageHeader } from "@/features/google/page-header";
import type { GoogleStatus } from "@/features/google/types";
import { IntegrationsSection } from "@/features/integrations/integrations-section";
import { ModelsSection } from "@/features/models/models-section";
import { TokensSection } from "@/features/tokens/tokens-section";
import { UsageSection } from "@/features/usage/usage-section";
import { cn } from "@/lib/utils";

const SCOPE_LABELS: Record<string, string> = {
  "https://www.googleapis.com/auth/gmail.modify": "Read, draft and send mail (no permanent delete)",
  "https://www.googleapis.com/auth/calendar.events": "Create and update events",
  "https://www.googleapis.com/auth/calendar.readonly": "Read calendars and free/busy",
  "https://www.googleapis.com/auth/contacts.readonly": "Read contacts",
  "https://www.googleapis.com/auth/contacts.other.readonly": "Read people you've emailed",
  "https://www.googleapis.com/auth/tasks": "Manage Google Tasks",
};

function Pill({ tone, children }: { tone: "success" | "warning" | "muted"; children: React.ReactNode }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium",
        tone === "success" && "bg-success-soft text-success",
        tone === "warning" && "bg-warning-soft text-warning",
        tone === "muted" && "bg-muted text-muted-foreground",
      )}
    >
      {children}
    </span>
  );
}

function GoogleCard({ status }: { status: GoogleStatus }) {
  const connect = useConnectGoogle();
  const disconnect = useDisconnectGoogle();
  const demo = status.mode === "demo";

  let pill = <Pill tone="muted">Not connected</Pill>;
  if (demo)
    pill = (
      <Pill tone="warning">
        <FlaskConical className="size-3" /> Demo data
      </Pill>
    );
  else if (status.needs_reconnect)
    pill = (
      <Pill tone="warning">
        <CircleAlert className="size-3" /> Reconnect needed
      </Pill>
    );
  else if (status.connected)
    pill = (
      <Pill tone="success">
        <CheckCircle2 className="size-3" /> Connected
      </Pill>
    );

  return (
    <section aria-labelledby="google-heading" className="rounded-xl border bg-surface">
      <header className="flex flex-wrap items-center gap-3 border-b p-4">
        <span className="grid size-9 place-items-center rounded-lg bg-primary-soft text-primary">
          <Mail className="size-4" />
        </span>
        <div className="min-w-0 flex-1">
          <h2 id="google-heading" className="font-medium">
            Google
          </h2>
          <p className="truncate text-sm text-muted-foreground">
            {status.email ?? "Gmail, Calendar, Contacts and Tasks"}
          </p>
        </div>
        {pill}
      </header>

      <div className="space-y-4 p-4 text-sm">
        {demo && (
          <p className="text-muted-foreground">
            Meridian is running with a simulated Google account (<code>GOOGLE_MODE=demo</code>). Nothing
            reaches a real mailbox. Set <code>GOOGLE_MODE=real</code> in <code>.env</code> to connect your
            own.
          </p>
        )}

        {!demo && !status.configured && (
          <div className="space-y-2 rounded-lg border border-dashed p-3">
            <p className="font-medium">Set up a Google OAuth client first</p>
            <ol className="list-decimal space-y-1 pl-5 text-muted-foreground">
              <li>Create a “Web application” OAuth client in Google Cloud Console.</li>
              <li>
                Add this authorised redirect URI:{" "}
                <code className="break-all text-foreground">{status.redirect_uri}</code>
              </li>
              <li>
                Put <code>GOOGLE_CLIENT_ID</code> and <code>GOOGLE_CLIENT_SECRET</code> in <code>.env</code>{" "}
                and restart.
              </li>
            </ol>
            <p className="text-muted-foreground">The full walkthrough is in docs/google-setup.md.</p>
          </div>
        )}

        {status.last_error && status.needs_reconnect && (
          <p className="rounded-lg bg-warning-soft p-3 text-warning">
            Google stopped accepting Meridian's access ({status.last_error}). Testing-mode apps expire after 7
            days; reconnect to continue.
          </p>
        )}

        {!demo && status.connected && (
          <div>
            <p className="mb-1.5 text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Permissions
            </p>
            <ul className="space-y-1">
              {Object.entries(SCOPE_LABELS).map(([scope, label]) => {
                const granted = status.scopes.includes(scope);
                return (
                  <li key={scope} className={cn("flex items-center gap-2", !granted && "text-warning")}>
                    {granted ? (
                      <CheckCircle2 className="size-3.5 text-success" />
                    ) : (
                      <CircleAlert className="size-3.5" />
                    )}
                    {label}
                    {!granted && " — not granted"}
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {!demo && status.configured && (
          <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={() => connect.mutate()} disabled={connect.isPending}>
              {connect.isPending ? <Spinner /> : <PlugZap />}
              {status.connected || status.needs_reconnect ? "Reconnect" : "Connect Google"}
              <ExternalLink className="opacity-60" />
            </Button>
            {(status.connected || status.needs_reconnect) && (
              <Button
                size="sm"
                variant="ghost"
                disabled={disconnect.isPending}
                onClick={() =>
                  disconnect.mutate(undefined, {
                    onSuccess: () => toast.success("Google disconnected and access revoked"),
                  })
                }
              >
                Disconnect
              </Button>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

export type SettingsSearch = { google?: string; google_error?: string };

/** `search` carries the result of the Google OAuth redirect; `onSeen` clears it from the URL. */
export function SettingsPage({ search = {}, onSeen }: { search?: SettingsSearch; onSeen?: () => void }) {
  const status = useGoogleStatus();

  useEffect(() => {
    if (search.google === "connected") toast.success("Google connected");
    if (search.google_error) toast.error(search.google_error);
    if (search.google || search.google_error) onSeen?.();
  }, [search.google, search.google_error, onSeen]);

  return (
    <div className="flex h-full flex-col">
      <PageHeader title="Settings" description="Connections, models and preferences." />
      <div className="mx-auto w-full max-w-2xl space-y-4 px-6 py-5">
        <h2 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">Connections</h2>
        {status.isLoading ? (
          <div className="h-40 animate-pulse rounded-xl border bg-muted/30" />
        ) : status.data ? (
          <GoogleCard status={status.data} />
        ) : (
          <p className="text-sm text-danger">Could not load the connection status.</p>
        )}
        <div className="pt-4">
          <ModelsSection />
        </div>
        <div className="pt-4">
          <UsageSection />
        </div>
        <div className="pt-4">
          <IntegrationsSection />
        </div>
        <div className="pt-4">
          <TokensSection />
        </div>
      </div>
    </div>
  );
}
