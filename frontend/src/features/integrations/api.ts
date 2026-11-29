import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";

// Mirrors backend/src/meridian/integrations/service.py.
export type Trust = "untrusted" | "trusted";

export interface ToolInfo {
  name: string;
  title: string;
  description: string;
  read_only: boolean;
  destructive: boolean | null;
  open_world: boolean | null;
  needs_approval: boolean;
}

export interface Integration {
  id: string;
  name: string;
  title: string;
  url: string;
  has_token: boolean;
  trust: Trust;
  enabled: boolean;
  status: "needs_review" | "approved" | "changed" | "disabled";
  tools: ToolInfo[];
  fingerprint: string;
  last_error: string | null;
}

export interface NewIntegration {
  title: string;
  url: string;
  token?: string;
  trust: Trust;
}

const KEY = ["integrations"] as const;

export function useIntegrations() {
  return useQuery({ queryKey: KEY, queryFn: () => api<Integration[]>("/api/integrations") });
}

function useChange<TInput>(fn: (input: TInput) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => qc.invalidateQueries({ queryKey: KEY }) });
}

export const useAddIntegration = () =>
  useChange((input: NewIntegration) => api<Integration>("/api/integrations", { json: input }));

export const useApproveIntegration = () =>
  useChange(({ id, fingerprint }: { id: string; fingerprint: string }) =>
    api<Integration>(`/api/integrations/${id}/approve`, { json: { fingerprint } }),
  );

export const useRefreshIntegration = () =>
  useChange((id: string) => api<Integration>(`/api/integrations/${id}/refresh`, { method: "POST" }));

export const useUpdateIntegration = () =>
  useChange(({ id, ...changes }: { id: string; trust?: Trust; enabled?: boolean }) =>
    api<Integration>(`/api/integrations/${id}`, { method: "PATCH", json: changes }),
  );

export const useRemoveIntegration = () =>
  useChange((id: string) => api<void>(`/api/integrations/${id}`, { method: "DELETE" }));
