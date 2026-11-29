import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api/client";
import type { Conversation, ConversationDetail, ModesResponse, Run, SendResult } from "./types";

export const chatKeys = {
  modes: ["modes"] as const,
  conversations: ["conversations"] as const,
  conversation: (id: string) => ["conversations", id] as const,
};

export function useModes() {
  return useQuery({
    queryKey: chatKeys.modes,
    queryFn: () => api<ModesResponse>("/api/modes"),
    staleTime: 60_000,
  });
}

export function useConversations() {
  return useQuery({
    queryKey: chatKeys.conversations,
    queryFn: () => api<Conversation[]>("/api/conversations"),
  });
}

export function useConversation(id: string) {
  return useQuery({
    queryKey: chatKeys.conversation(id),
    queryFn: () => api<ConversationDetail>(`/api/conversations/${id}`),
    retry: false,
  });
}

type SendInput = { content: string; modeId?: string | null };

function sendMessage(conversationId: string, { content, modeId }: SendInput) {
  return api<SendResult>(`/api/conversations/${conversationId}/messages`, {
    json: { content, ...(modeId ? { mode_id: modeId } : {}) },
  });
}

/** Send a message in an existing conversation; the new run streams immediately. */
export function useSendMessage(conversationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: SendInput) => sendMessage(conversationId, input),
    onSuccess: ({ message, run }) => {
      qc.setQueryData<ConversationDetail>(chatKeys.conversation(conversationId), (old) =>
        old ? { ...old, messages: [...old.messages, message], active_run: run } : old,
      );
      void qc.invalidateQueries({ queryKey: chatKeys.conversations, exact: true });
    },
  });
}

/** Answer the latest user message again in another mode. */
export function useRetryMessage(conversationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ messageId, modeId }: { messageId: string; modeId: string }) =>
      api<Run>(`/api/conversations/${conversationId}/messages/${messageId}/retry`, {
        json: { mode_id: modeId },
      }),
    onSuccess: (run) => {
      qc.setQueryData<ConversationDetail>(chatKeys.conversation(conversationId), (old) =>
        old ? { ...old, mode_id: run.mode_id, active_run: run } : old,
      );
    },
  });
}

/** Create a conversation and send its first message. */
export function useStartConversation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (input: SendInput) => {
      const conversation = await api<Conversation>("/api/conversations", { json: {} });
      const result = await sendMessage(conversation.id, input);
      return { conversation, ...result };
    },
    onSuccess: ({ conversation, message, run }) => {
      qc.setQueryData<ConversationDetail>(chatKeys.conversation(conversation.id), {
        ...conversation,
        mode_id: run.mode_id,
        messages: [message],
        proposals: [],
        active_run: run,
      });
      void qc.invalidateQueries({ queryKey: chatKeys.conversations, exact: true });
    },
  });
}

export function useCancelRun() {
  return useMutation({
    mutationFn: (runId: string) => api<Run>(`/api/runs/${runId}/cancel`, { method: "POST" }),
  });
}

export function useDeleteConversation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api<void>(`/api/conversations/${id}`, { method: "DELETE" }),
    onSuccess: (_, id) => {
      qc.removeQueries({ queryKey: chatKeys.conversation(id) });
      qc.setQueryData<Conversation[]>(chatKeys.conversations, (old) => old?.filter((c) => c.id !== id));
    },
  });
}

const MODE_KEY = "meridian.mode";

/**
 * The mode used for the next message: the one picked here, else the conversation's last mode,
 * else the owner's last choice, else the server default - whichever is currently available.
 */
export function useModeSelection(conversationMode?: string | null) {
  const modes = useModes();
  const [picked, setPicked] = useState<string | null>(null);
  const list = modes.data?.modes ?? [];
  const available = (id: string | null | undefined) => !!id && list.some((m) => m.id === id && m.available);
  const stored = localStorage.getItem(MODE_KEY);
  const modeId = [picked, conversationMode, stored, modes.data?.default].find(available) ?? null;
  const select = (id: string) => {
    setPicked(id);
    localStorage.setItem(MODE_KEY, id);
  };
  return {
    modes: list,
    modeId,
    mode: list.find((m) => m.id === modeId),
    defaultId: modes.data?.default ?? null,
    select,
    loading: modes.isLoading,
  };
}
