import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  useNavigate,
} from "@tanstack/react-router";
import { Construction } from "lucide-react";
import { EmptyState } from "@/components/empty-state";
import { AppShell } from "@/components/shell/app-shell";
import { NAV_SECTIONS } from "@/components/shell/nav";
import { Spinner } from "@/components/ui/spinner";
import { useMe } from "@/features/auth/api";
import { LoginPage } from "@/features/auth/login-page";
import { ConversationPage, NewChatPage } from "@/features/chat/chat-page";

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

const placeholderRoutes = NAV_SECTIONS.flatMap((s) => s.items)
  .filter((item) => item.to !== "/")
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
  appRoute.addChildren([chatRoute, conversationRoute, ...placeholderRoutes]),
]);

export function buildRouter(queryClient: QueryClient) {
  return createRouter({ routeTree, context: { queryClient }, defaultPreload: "intent" });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof buildRouter>;
  }
}
