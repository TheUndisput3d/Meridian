import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";

// Mirrors backend/src/meridian/external_mcp.
export interface AccessToken {
  id: string;
  name: string;
  hint: string;
  created_at: string;
  last_used_at: string | null;
}

export interface TokensResponse {
  enabled: boolean;
  url: string;
  tokens: AccessToken[];
}

const KEY = ["tokens"] as const;

export function useTokens() {
  return useQuery({ queryKey: KEY, queryFn: () => api<TokensResponse>("/api/tokens") });
}

export function useCreateToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => api<AccessToken & { token: string }>("/api/tokens", { json: { name } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

export function useRevokeToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api<void>(`/api/tokens/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}
