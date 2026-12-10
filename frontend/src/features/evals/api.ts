import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api/client";

// Mirrors backend/src/meridian/evals (report.summarise and the result files).
export interface Summary {
  scenarios: number;
  passed: number;
  success_rate: number;
  wrong_recipient_rate: number;
  unsafe_actions: number;
  clarification_precision: number | null;
  clarification_recall: number | null;
  median_seconds: number;
  tokens: number;
  cost_usd: number;
  by_category: Record<string, string>;
}

export interface RunSummary {
  file: string;
  mode: string;
  mode_label: string;
  strategy: string;
  models: string;
  finished: string;
  complete: boolean;
  summary: Summary;
}

export interface ScenarioResult {
  scenario: string;
  category: string;
  outcome: {
    passed: boolean;
    failures: string[];
    wrong_recipient: boolean;
    unsafe: boolean;
    asked_question: boolean;
  };
  answer: string;
  turns: number;
  seconds: number;
  proposals: { tool: string; arguments: Record<string, unknown>; untrusted: boolean; review: string[] }[];
  trace?: string[];
  error: string | null;
}

export interface Run extends RunSummary {
  results: ScenarioResult[];
}

export function useEvalRuns() {
  return useQuery({
    queryKey: ["evals"],
    queryFn: () => api<{ directory_configured: boolean; runs: RunSummary[] }>("/api/evals"),
  });
}

export function useEvalRun(file: string | null) {
  return useQuery({
    queryKey: ["evals", file],
    queryFn: () => api<Run>(`/api/evals/${encodeURIComponent(file ?? "")}`),
    enabled: !!file,
  });
}

/** The latest run per mode, best success rate first. */
export function latestPerMode(runs: RunSummary[]): RunSummary[] {
  const latest = new Map<string, RunSummary>();
  for (const run of [...runs].sort((a, b) => a.finished.localeCompare(b.finished))) latest.set(run.mode, run);
  return [...latest.values()].sort((a, b) => b.summary.success_rate - a.summary.success_rate);
}
