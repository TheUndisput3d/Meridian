import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api/client";

// Mirrors backend/src/meridian/llm/usage.py. Decimals arrive as strings.
export interface Spend {
  spent_usd: string;
  cap_usd: string;
}

export interface UsageDay {
  day: string;
  cost_usd: string;
  calls: number;
  tokens: number;
}

export interface ModelUsage {
  model: string;
  label: string;
  provider: string;
  paid: boolean;
  calls: number;
  errors: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cost_usd: string;
  avg_latency_ms: number | null;
}

export interface Usage {
  today: Spend;
  month: Spend;
  per_run_cap_usd: string;
  days: UsageDay[];
  models: ModelUsage[];
}

export function useUsage() {
  return useQuery({ queryKey: ["usage"], queryFn: () => api<Usage>("/api/usage"), refetchInterval: 60_000 });
}
