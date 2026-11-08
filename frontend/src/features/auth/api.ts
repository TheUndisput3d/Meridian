import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, api } from "@/lib/api/client";

export type Me = { id: string; email: string; display_name: string };

export const authKeys = { me: ["auth", "me"] as const, setup: ["auth", "setup"] as const };

export function useMe() {
  return useQuery({
    queryKey: authKeys.me,
    queryFn: async () => {
      try {
        return await api<Me>("/api/auth/me");
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: 60_000,
    retry: false,
  });
}

export function useSetupStatus() {
  return useQuery({
    queryKey: authKeys.setup,
    queryFn: () => api<{ needs_setup: boolean }>("/api/auth/setup"),
    staleTime: Number.POSITIVE_INFINITY,
  });
}

export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; password: string }) => api<Me>("/api/auth/login", { json: body }),
    onSuccess: (me) => qc.setQueryData(authKeys.me, me),
  });
}

export function useSetup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; display_name: string; password: string }) =>
      api<Me>("/api/auth/setup", { json: body }),
    onSuccess: (me) => {
      qc.setQueryData(authKeys.me, me);
      qc.setQueryData(authKeys.setup, { needs_setup: false });
    },
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>("/api/auth/logout", { method: "POST" }),
    onSettled: () => qc.setQueryData(authKeys.me, null),
  });
}
