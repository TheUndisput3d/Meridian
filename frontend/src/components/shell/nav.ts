import {
  Activity,
  BookOpen,
  Brain,
  CalendarDays,
  CheckSquare,
  FlaskConical,
  Inbox,
  type LucideIcon,
  MessageSquare,
  Settings,
  ShieldCheck,
} from "lucide-react";

export type NavItem = { to: string; label: string; icon: LucideIcon };

export const NAV_SECTIONS: { title?: string; items: NavItem[] }[] = [
  { items: [{ to: "/", label: "Chat", icon: MessageSquare }] },
  {
    title: "Workspace",
    items: [
      { to: "/inbox", label: "Inbox", icon: Inbox },
      { to: "/calendar", label: "Calendar", icon: CalendarDays },
      { to: "/tasks", label: "Tasks", icon: CheckSquare },
    ],
  },
  {
    title: "Agent",
    items: [
      { to: "/approvals", label: "Approvals", icon: ShieldCheck },
      { to: "/activity", label: "Activity", icon: Activity },
      { to: "/memory", label: "Memory", icon: Brain },
      { to: "/docs", label: "Docs", icon: BookOpen },
      { to: "/evals", label: "Evals", icon: FlaskConical },
    ],
  },
  { items: [{ to: "/settings", label: "Settings", icon: Settings }] },
];
