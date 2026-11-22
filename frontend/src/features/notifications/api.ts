import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";

export type Notification = {
  id: string;
  kind: "reply" | "brief" | "action" | string;
  title: string;
  body: string;
  link: string;
  read_at: string | null;
  created_at: string;
};

export type NotificationList = { unread: number; items: Notification[] };

const KEY = ["notifications"] as const;

export function useNotifications() {
  return useQuery({
    queryKey: KEY,
    queryFn: () => api<NotificationList>("/api/notifications"),
    refetchInterval: 30_000,
  });
}

export function useMarkRead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string | "all") =>
      api<void>(id === "all" ? "/api/notifications/read-all" : `/api/notifications/${id}/read`, {
        method: "POST",
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: KEY }),
  });
}
