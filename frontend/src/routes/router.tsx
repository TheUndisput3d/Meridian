import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  useNavigate,
} from "@tanstack/react-router";
import { Construction } from "lucide-react";
import { useCallback } from "react";
import { EmptyState } from "@/components/empty-state";
import { AppShell } from "@/components/shell/app-shell";
import { NAV_SECTIONS } from "@/components/shell/nav";
import { Spinner } from "@/components/ui/spinner";
import { ActivityPage } from "@/features/actions/activity-page";
import { ApprovalsPage } from "@/features/actions/approvals-page";
import { useMe } from "@/features/auth/api";
import { LoginPage } from "@/features/auth/login-page";
import { ConversationPage, NewChatPage } from "@/features/chat/chat-page";
import { DocsPage } from "@/features/docs/docs-page";
import { EvalsPage } from "@/features/evals/evals-page";
import { CalendarPage } from "@/features/google/calendar-page";
import { InboxPage } from "@/features/google/inbox-page";
import { TasksPage } from "@/features/google/tasks-page";
import { MemoryPage } from "@/features/memory/memory-page";
import { SettingsPage, type SettingsSearch } from "@/features/settings/settings-page";

function AuthGate() {
  const me = useMe();
  if (me.isLoading) {
    return (
      <div className="grid h-dvh place-items-center text-muted-foreground">
        <Spinner className="size-5" />
      </div>
    );
  }
  return me.data ? <AppShell /> : <LoginPage />;
}

const rootRoute = createRootRouteWithContext<{ queryClient: QueryClient }>()({ component: Outlet });

const appRoute = createRoute({ getParentRoute: () => rootRoute, id: "app", component: AuthGate });

function NewChat() {
  const navigate = useNavigate();
  return (
    <NewChatPage onStarted={(id) => navigate({ to: "/c/$conversationId", params: { conversationId: id } })} />
  );
}

const chatRoute = createRoute({ getParentRoute: () => appRoute, path: "/", component: NewChat });

const conversationRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/c/$conversationId",
  component: function Conversation() {
    const { conversationId } = conversationRoute.useParams();
    // Keyed so switching conversations resets drafts, scroll and the live run.
    return <ConversationPage key={conversationId} conversationId={conversationId} />;
  },
});

const inboxRoute = createRoute({ getParentRoute: () => appRoute, path: "/inbox", component: InboxPage });
const calendarRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/calendar",
  component: CalendarPage,
});
const tasksRoute = createRoute({ getParentRoute: () => appRoute, path: "/tasks", component: TasksPage });

const settingsRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/settings",
  validateSearch: (search: Record<string, unknown>): SettingsSearch => ({
    google: typeof search.google === "string" ? search.google : undefined,
    google_error: typeof search.google_error === "string" ? search.google_error : undefined,
  }),
  component: function Settings() {
    const search = settingsRoute.useSearch();
    const navigate = useNavigate();
    const clear = useCallback(() => navigate({ to: "/settings", search: {}, replace: true }), [navigate]);
    return <SettingsPage search={search} onSeen={clear} />;
  },
});

const approvalsRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/approvals",
  component: ApprovalsPage,
});
const activityRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/activity",
  component: ActivityPage,
});

const memoryRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/memory",
  component: MemoryPage,
});

const docsRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/docs",
  component: DocsPage,
});

const evalsRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/evals",
  component: EvalsPage,
});

const pageRoutes = [
  inboxRoute,
  calendarRoute,
  tasksRoute,
  approvalsRoute,
  activityRoute,
  memoryRoute,
  docsRoute,
  evalsRoute,
  settingsRoute,
];
// Read the path from the options: fullPath only exists once the route tree is built (reading it
// earlier throws "Invariant failed" and the app renders nothing).
const BUILT = new Set<string>(pageRoutes.map((r) => (r.options as { path: string }).path));

const placeholderRoutes = NAV_SECTIONS.flatMap((s) => s.items)
  .filter((item) => item.to !== "/" && !BUILT.has(item.to))
  .map((item) =>
    createRoute({
      getParentRoute: () => appRoute,
      path: item.to,
      component: () => (
        <EmptyState
          icon={Construction}
          title={item.label}
          description="This screen is coming in a later milestone."
        />
      ),
    }),
  );

const routeTree = rootRoute.addChildren([
  appRoute.addChildren([chatRoute, conversationRoute, ...pageRoutes, ...placeholderRoutes]),
]);

export function buildRouter(queryClient: QueryClient) {
  return createRouter({ routeTree, context: { queryClient }, defaultPreload: "intent" });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof buildRouter>;
  }
}
