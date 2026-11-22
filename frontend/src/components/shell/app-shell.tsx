import { Link, Outlet } from "@tanstack/react-router";
import { LogOut, Moon, PanelLeftClose, PanelLeftOpen, SquarePen, Sun } from "lucide-react";
import { useState } from "react";
import { BrandMark } from "@/components/brand";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/tooltip";
import { usePendingCount } from "@/features/actions/api";
import { useLogout, useMe } from "@/features/auth/api";
import { ConversationList } from "@/features/chat/conversation-list";
import { NotificationBell } from "@/features/notifications/bell";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { NAV_SECTIONS } from "./nav";

export function AppShell() {
  const [collapsed, setCollapsed] = useState(false);
  const { theme, toggle } = useTheme();
  const me = useMe();
  const pending = usePendingCount();
  const logout = useLogout();

  return (
    <div className="flex h-dvh overflow-hidden">
      <aside
        className={cn(
          "flex shrink-0 flex-col border-r bg-surface transition-[width] duration-200",
          collapsed ? "w-[60px]" : "w-60",
        )}
      >
        <div className="flex h-14 items-center gap-2.5 px-3.5">
          <BrandMark className="size-7 shrink-0" />
          {!collapsed && <span className="font-semibold tracking-tight">Meridian</span>}
        </div>

        <div className="px-2 pt-1">
          {collapsed ? (
            <Tooltip label="New chat">
              <Button asChild variant="secondary" size="icon" className="w-full">
                <Link to="/" aria-label="New chat">
                  <SquarePen />
                </Link>
              </Button>
            </Tooltip>
          ) : (
            <Button asChild variant="secondary" className="w-full justify-start">
              <Link to="/">
                <SquarePen /> New chat
              </Link>
            </Button>
          )}
        </div>

        <nav aria-label="Main" className="flex-1 space-y-5 overflow-y-auto px-2 py-3">
          {NAV_SECTIONS.map((section, i) => (
            <div key={section.title ?? i} className="space-y-0.5">
              {section.title && !collapsed && (
                <p className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wider text-muted-foreground/70">
                  {section.title}
                </p>
              )}
              {section.items.map(({ to, label, icon: Icon }) => {
                const link = (
                  <Link
                    key={to}
                    to={to}
                    activeOptions={{ exact: to === "/" }}
                    className={cn(
                      "flex h-8 items-center gap-2.5 rounded-md px-2.5 text-sm text-muted-foreground transition-colors",
                      "hover:bg-muted hover:text-foreground",
                      "data-[status=active]:bg-primary-soft data-[status=active]:text-foreground",
                      collapsed && "justify-center px-0",
                    )}
                  >
                    <span className="relative">
                      <Icon className="size-4 shrink-0" />
                      {to === "/approvals" && pending > 0 && collapsed && (
                        <span className="absolute -top-1 -right-1 size-2 rounded-full bg-warning" />
                      )}
                    </span>
                    {!collapsed && <span>{label}</span>}
                    {!collapsed && to === "/approvals" && pending > 0 && (
                      <span className="ml-auto rounded-full bg-warning-soft px-1.5 text-xs font-medium text-warning">
                        {pending}
                        <span className="sr-only"> waiting</span>
                      </span>
                    )}
                  </Link>
                );
                return collapsed ? (
                  <Tooltip key={to} label={label}>
                    {link}
                  </Tooltip>
                ) : (
                  link
                );
              })}
            </div>
          ))}
          {!collapsed && <ConversationList />}
        </nav>

        <div className={cn("flex items-center gap-1 border-t p-2", collapsed && "flex-col")}>
          {!collapsed && me.data && (
            <div className="min-w-0 flex-1 px-1.5">
              <p className="truncate text-sm font-medium">{me.data.display_name}</p>
              <p className="truncate text-xs text-muted-foreground">{me.data.email}</p>
            </div>
          )}
          <Button
            variant="ghost"
            size="icon"
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            onClick={toggle}
          >
            {theme === "dark" ? <Sun /> : <Moon />}
          </Button>
          <Button variant="ghost" size="icon" aria-label="Sign out" onClick={() => logout.mutate()}>
            <LogOut />
          </Button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-2 border-b px-3">
          <Button
            variant="ghost"
            size="icon"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setCollapsed((c) => !c)}
          >
            {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
          </Button>
          <div className="ml-auto">
            <NotificationBell />
          </div>
        </header>
        <main className="min-h-0 flex-1 overflow-y-auto">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
