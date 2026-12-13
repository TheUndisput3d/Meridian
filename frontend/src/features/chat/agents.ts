import {
  BookOpen,
  Brain,
  CalendarDays,
  CheckSquare,
  Globe,
  type LucideIcon,
  Mail,
  Sparkles,
  Users,
} from "lucide-react";

export type AgentLook = { label: string; icon: LucideIcon; tone: string };

// Each specialist keeps one colour everywhere it appears.
export const AGENTS: Record<string, AgentLook> = {
  front: { label: "Meridian", icon: Sparkles, tone: "text-primary bg-primary-soft" },
  router: { label: "Front desk", icon: Sparkles, tone: "text-primary bg-primary-soft" },
  // Answers written before the agents shared one conversation were stored under this name.
  orchestrator: { label: "Orchestrator", icon: Sparkles, tone: "text-primary bg-primary-soft" },
  people: { label: "People", icon: Users, tone: "text-pink-500 bg-pink-500/12" },
  mail: { label: "Mail", icon: Mail, tone: "text-sky-500 bg-sky-500/12" },
  calendar: { label: "Calendar", icon: CalendarDays, tone: "text-emerald-500 bg-emerald-500/12" },
  tasks: { label: "Tasks", icon: CheckSquare, tone: "text-amber-500 bg-amber-500/12" },
  knowledge: { label: "Knowledge", icon: BookOpen, tone: "text-violet-500 bg-violet-500/12" },
  memory: { label: "Memory", icon: Brain, tone: "text-rose-500 bg-rose-500/12" },
  research: { label: "Research", icon: Globe, tone: "text-cyan-500 bg-cyan-500/12" },
};

export function agentLook(name: string): AgentLook {
  return AGENTS[name] ?? { label: name, icon: Sparkles, tone: "text-muted-foreground bg-muted" };
}

/** "calendar__list_events" -> "list events" */
export function toolLabel(tool: string): string {
  const name = tool.includes("__") ? tool.split("__").slice(1).join("__") : tool;
  return name.replaceAll("_", " ");
}

export function formatMs(ms: number | null | undefined): string {
  if (ms == null) return "";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}
