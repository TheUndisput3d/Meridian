import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api } from "@/lib/api/client";
import { type ActionEntry, IN_FLIGHT, type Proposal } from "./types";

export const actionKeys = {
  proposal: (id: string) => ["proposals", id] as const,
  list: (status: string) => ["proposals", "list", status] as const,
  activity: ["activity"] as const,
};

/** One proposal, seeded from the chat or list data, polled while it is being carried out. */
export function useProposal(initial: Proposal) {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: actionKeys.proposal(initial.id),
    queryFn: () => api<Proposal>(`/api/proposals/${initial.id}`),
    initialData: initial,
    staleTime: 5_000,
    refetchInterval: (query) => (IN_FLIGHT.includes(query.state.data?.status ?? "pending") ? 1_000 : false),
  });
  // When an approved action settles, its conversation may have more to show: if it failed, the
  // assistant starts a reply about it. Refresh the conversation so that reply is picked up.
  const status = query.data.status;
  const previous = useRef(status);
  const conversationId = initial.conversation_id;
  useEffect(() => {
    const was = previous.current;
    previous.current = status;
    if (conversationId && was !== status && IN_FLIGHT.includes(was) && !IN_FLIGHT.includes(status)) {
      void qc.invalidateQueries({ queryKey: ["conversations", conversationId] });
    }
  }, [status, conversationId, qc]);
  return query;
}

export function useProposals(status: "open" | "pending" | "all") {
  return useQuery({
    queryKey: actionKeys.list(status),
    queryFn: () => api<Proposal[]>(`/api/proposals?status=${status}`),
    refetchInterval: 10_000,
  });
}

export function usePendingCount() {
  const pending = useProposals("pending");
  return pending.data?.length ?? 0;
}

export function useUndo() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api<ActionEntry>(`/api/activity/${id}/undo`, { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: actionKeys.activity }),
  });
}

export function useActivity() {
  return useQuery({ queryKey: actionKeys.activity, queryFn: () => api<ActionEntry[]>("/api/activity") });
}

function useProposalMutation<V>(request: (p: Proposal, vars: V) => Promise<Proposal>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ proposal, vars }: { proposal: Proposal; vars: V }) => request(proposal, vars),
    onSuccess: (updated) => {
      qc.setQueryData(actionKeys.proposal(updated.id), updated);
      void qc.invalidateQueries({ queryKey: ["proposals", "list"] });
      void qc.invalidateQueries({ queryKey: actionKeys.activity });
    },
  });
}

export const useApprove = () =>
  useProposalMutation<void>((p) =>
    api<Proposal>(`/api/proposals/${p.id}/approve`, {
      json: { version: p.version, arguments_hash: p.arguments_hash },
    }),
  );

export const useReject = () =>
  useProposalMutation<void>((p) =>
    api<Proposal>(`/api/proposals/${p.id}/reject`, { json: { version: p.version } }),
  );

export const useEdit = () =>
  useProposalMutation<Record<string, unknown>>((p, changes) =>
    api<Proposal>(`/api/proposals/${p.id}`, { method: "PATCH", json: { version: p.version, changes } }),
  );

export const useRetry = () =>
  useProposalMutation<void>((p) => api<Proposal>(`/api/proposals/${p.id}/retry`, { method: "POST" }));
