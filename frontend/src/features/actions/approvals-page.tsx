import { Link } from "@tanstack/react-router";
import { MessageSquare, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { EmptyState } from "@/components/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { PageHeader } from "@/features/google/page-header";
import { cn } from "@/lib/utils";
import { useProposals } from "./api";
import { ProposalCard } from "./proposal-card";

const TABS = [
  { id: "open", label: "Waiting" },
  { id: "all", label: "All" },
] as const;

export function ApprovalsPage() {
  const [tab, setTab] = useState<(typeof TABS)[number]["id"]>("open");
  const proposals = useProposals(tab);
  const items = proposals.data ?? [];
  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Approvals"
        description="Everything Meridian wants to send or book on your behalf. Nothing leaves your account until you confirm it."
        actions={
          <div role="tablist" aria-label="Filter" className="flex rounded-md border p-0.5">
            {TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={tab === t.id}
                onClick={() => setTab(t.id)}
                className={cn(
                  "rounded px-3 py-1 text-sm text-muted-foreground",
                  tab === t.id && "bg-muted text-foreground",
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
        }
      />
      <div className="min-h-0 flex-1 overflow-y-auto">
        {proposals.isLoading ? (
          <div className="grid h-40 place-items-center text-muted-foreground">
            <Spinner className="size-5" />
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={ShieldCheck}
            title={tab === "open" ? "Nothing waiting for you" : "No actions yet"}
            description="When you ask Meridian to send an email or book a meeting, it appears here for one-click approval."
          />
        ) : (
          <div className="mx-auto w-full max-w-2xl space-y-4 px-4 py-6">
            {items.map((p) => (
              <div key={p.id} className="space-y-1.5">
                <div className="flex items-center justify-between text-xs text-muted-foreground">
                  <time dateTime={p.created_at}>{new Date(p.created_at).toLocaleString()}</time>
                  {p.conversation_id && (
                    <Link
                      to="/c/$conversationId"
                      params={{ conversationId: p.conversation_id }}
                      className="inline-flex items-center gap-1 hover:text-foreground"
                    >
                      <MessageSquare className="size-3" /> Open conversation
                    </Link>
                  )}
                </div>
                <ProposalCard proposal={p} />
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
