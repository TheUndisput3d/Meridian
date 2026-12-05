import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { chatKeys } from "@/features/chat/api";
import { api } from "@/lib/api/client";

// Mirrors backend/src/meridian/llm/routes.py.
export type RoleName = "orchestrator" | "specialist" | "reviewer";

export interface ModelInfo {
  id: string;
  label: string;
  provider: string;
  paid: boolean;
  tool_calling: string;
  available: boolean;
}

export interface ModeRoles {
  id: string;
  label: string;
  roles: { role: RoleName; configured: string; override: string | null }[];
}

export interface ModelsResponse {
  models: ModelInfo[];
  modes: ModeRoles[];
}

const KEY = ["models"] as const;

export function useModels() {
  return useQuery({ queryKey: KEY, queryFn: () => api<ModelsResponse>("/api/models") });
}

export function useSetOverrides() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      modeId,
      choices,
    }: {
      modeId: string;
      choices: Partial<Record<RoleName, string | null>>;
    }) =>
      api<ModelsResponse>(`/api/models/overrides/${encodeURIComponent(modeId)}`, {
        method: "PUT",
        json: choices,
      }),
    onSuccess: (data) => {
      qc.setQueryData(KEY, data);
      // The mode picker shows each mode's models and whether it is paid or available.
      qc.invalidateQueries({ queryKey: chatKeys.modes });
    },
  });
}
