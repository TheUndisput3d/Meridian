import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ApiError, api } from "@/lib/api/client";
import type { EventsResult, GoogleStatus, InboxResult, TasksResult, ThreadView } from "./types";

export const googleKeys = {
  status: ["google", "status"] as const,
  inbox: (q: string) => ["google", "inbox", q] as const,
  thread: (id: string) => ["google", "thread", id] as const,
  events: (start: string, end: string) => ["google", "events", start, end] as const,
  tasks: ["google", "tasks"] as const,
};

/** 409 means "connect (or reconnect) Google first": retrying won't help. */
const retry = (count: number, error: unknown) =>
  !(error instanceof ApiError && error.status < 500) && count < 2;

export function useGoogleStatus() {
  return useQuery({ queryKey: googleKeys.status, queryFn: () => api<GoogleStatus>("/api/google/status") });
}

export function useConnectGoogle() {
  return useMutation({
    mutationFn: () => api<{ authorization_url: string }>("/api/google/connect", { method: "POST" }),
    onSuccess: ({ authorization_url }) => {
      window.location.assign(authorization_url);
    },
    onError: (error) => {
      const title = error instanceof ApiError ? error.title : "Could not reach Meridian";
      toast.error(`Could not start Google sign-in: ${title}`, {
        description:
          error instanceof ApiError && error.status === 403
            ? "Sign out and back in, then try again."
            : undefined,
      });
    },
  });
}

export function useDisconnectGoogle() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>("/api/google/disconnect", { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["google"] }),
  });
}

export function useInbox(q: string) {
  return useQuery({
    queryKey: googleKeys.inbox(q),
    queryFn: () => api<InboxResult>(`/api/workspace/inbox?${new URLSearchParams({ q })}`),
    placeholderData: keepPreviousData,
    retry,
  });
}

export function useThread(id: string | null) {
  return useQuery({
    queryKey: googleKeys.thread(id ?? ""),
    queryFn: () => api<ThreadView>(`/api/workspace/threads/${encodeURIComponent(id ?? "")}`),
    enabled: id !== null,
    retry,
  });
}

export function useEvents(start: string, end: string) {
  return useQuery({
    queryKey: googleKeys.events(start, end),
    queryFn: () => api<EventsResult>(`/api/workspace/events?${new URLSearchParams({ start, end })}`),
    placeholderData: keepPreviousData,
    retry,
  });
}

export function useTasks() {
  return useQuery({
    queryKey: googleKeys.tasks,
    queryFn: () => api<TasksResult>("/api/workspace/tasks"),
    retry,
  });
}
