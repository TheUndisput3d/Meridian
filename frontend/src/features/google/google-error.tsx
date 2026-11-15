import { Link } from "@tanstack/react-router";
import { PlugZap, TriangleAlert } from "lucide-react";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/client";

/** What to show when a Google-backed screen can't load. */
export function GoogleError({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  if (error instanceof ApiError && error.status === 409) {
    return (
      <EmptyState
        icon={PlugZap}
        title={error.title}
        description={error.detail ?? "Connect your Google account to see it here."}
        action={
          <Button asChild size="sm">
            <Link to="/settings">Open Settings</Link>
          </Button>
        }
      />
    );
  }
  return (
    <EmptyState
      icon={TriangleAlert}
      title={error instanceof ApiError ? error.title : "Something went wrong"}
      description={error instanceof Error ? error.message : "Try again in a moment."}
      action={
        onRetry && (
          <Button size="sm" variant="secondary" onClick={onRetry}>
            Try again
          </Button>
        )
      }
    />
  );
}
