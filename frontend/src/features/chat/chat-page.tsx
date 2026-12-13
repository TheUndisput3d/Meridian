import { useQueryClient } from "@tanstack/react-query";
import { CalendarClock, FileSearch, Mail, MessageSquareOff, Sunrise } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { EmptyState } from "@/components/empty-state";
import { Spinner } from "@/components/ui/spinner";
import type { Proposal } from "@/features/actions/types";
import { ApiError } from "@/lib/api/client";
import {
  chatKeys,
  useCancelRun,
  useConversation,
  useModeSelection,
  useRetryMessage,
  useSendMessage,
  useStartConversation,
} from "./api";
import { Composer } from "./composer";
import { AssistantMessage, EventNote, LiveAssistantMessage, UserMessage } from "./messages";
import { ModePicker } from "./mode-picker";
import { retryOffer } from "./retry";
import { useRunStream } from "./use-run-stream";

const SUGGESTIONS = [
  { icon: Sunrise, text: "What's on my plate today?" },
  { icon: Mail, text: "Email Dana that I'm running 10 minutes late." },
  { icon: CalendarClock, text: "Book 30 minutes with Sam next week, afternoons." },
  { icon: FileSearch, text: "Find the notice-period clause in my lease." },
];

function errorMessage(error: unknown) {
  return error instanceof ApiError ? (error.detail ?? error.title) : "Something went wrong. Try again.";
}

function Disclaimer() {
  return (
    <p className="pt-2 text-center text-xs text-muted-foreground/70">
      Meridian can make mistakes. Nothing is sent or booked until you confirm it.
    </p>
  );
}

export function NewChatPage({ onStarted }: { onStarted: (conversationId: string) => void }) {
  const [draft, setDraft] = useState("");
  const selection = useModeSelection();
  const start = useStartConversation();

  const send = (content: string) =>
    start.mutate(
      { content, modeId: selection.modeId },
      {
        onSuccess: ({ conversation }) => onStarted(conversation.id),
        onError: (error) => toast.error(errorMessage(error)),
      },
    );

  return (
    <div className="flex min-h-full flex-col items-center justify-center px-4 py-10">
      <div className="w-full max-w-2xl space-y-6">
        <div className="space-y-1.5 text-center animate-rise">
          <h1 className="text-2xl font-semibold tracking-tight">What can I take off your plate?</h1>
          <p className="text-muted-foreground">
            A team of agents for your mail, calendar, contacts, tasks and documents.
          </p>
        </div>
        <Composer
          value={draft}
          onChange={setDraft}
          onSubmit={send}
          sending={start.isPending}
          autoFocus
          toolbar={
            <ModePicker modes={selection.modes} value={selection.modeId} onChange={selection.select} />
          }
        />
        <div className="grid gap-2 sm:grid-cols-2">
          {SUGGESTIONS.map(({ icon: Icon, text }) => (
            <button
              key={text}
              type="button"
              onClick={() => setDraft(text)}
              className="flex items-center gap-2.5 rounded-lg border bg-surface px-3 py-2.5 text-left text-sm text-muted-foreground transition-colors hover:border-ring/40 hover:text-foreground"
            >
              <Icon className="size-4 shrink-0" />
              {text}
            </button>
          ))}
        </div>
        <Disclaimer />
      </div>
    </div>
  );
}

function useStickToBottom(key: string) {
  const ref = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const onScroll = () => {
    const el = ref.current;
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 96;
  };
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-run whenever the content changes
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [key]);
  return { ref, onScroll };
}

export function ConversationPage({ conversationId }: { conversationId: string }) {
  const qc = useQueryClient();
  const conversation = useConversation(conversationId);
  const selection = useModeSelection(conversation.data?.mode_id);
  const sendMessage = useSendMessage(conversationId);
  const retryMessage = useRetryMessage(conversationId);
  const cancel = useCancelRun();
  const [draft, setDraft] = useState("");

  const activeRun = conversation.data?.active_run ?? null;
  const run = useRunStream(activeRun?.id, () => {
    void qc.invalidateQueries({ queryKey: chatKeys.conversation(conversationId) });
    void qc.invalidateQueries({ queryKey: chatKeys.conversations, exact: true });
  });
  const messages = conversation.data?.messages ?? [];
  const proposalsByRun = useMemo(() => {
    const byRun = new Map<string, Proposal[]>();
    for (const p of conversation.data?.proposals ?? []) {
      if (!p.run_id) continue;
      byRun.set(p.run_id, [...(byRun.get(p.run_id) ?? []), p]);
    }
    return byRun;
  }, [conversation.data?.proposals]);
  const busy = !!activeRun;
  // A failed local answer can be retried once in a paid mode (only the latest answer).
  const last = messages.at(-1);
  const lastUser = messages.findLast((m) => m.role === "user");
  // Only an answer to the owner's own message can be retried, not one that followed an event.
  const offer =
    !busy && last?.role === "assistant" && lastUser && messages.at(-2) === lastUser
      ? retryOffer(last, selection.modes, selection.defaultId)
      : null;
  const retry =
    offer && lastUser
      ? {
          label: offer.label,
          pending: retryMessage.isPending,
          onRetry: () =>
            retryMessage.mutate(
              { messageId: lastUser.id, modeId: offer.id },
              { onError: (error) => toast.error(errorMessage(error)) },
            ),
        }
      : undefined;
  const title = conversation.data?.title;
  useEffect(() => {
    document.title = title ? `${title} · Meridian` : "Meridian";
    return () => {
      document.title = "Meridian";
    };
  }, [title]);
  const scroll = useStickToBottom(
    `${messages.length}:${run?.answer.length ?? 0}:${run?.timeline.length ?? 0}:${run?.proposals.length ?? 0}:${run?.phase ?? ""}`,
  );

  if (conversation.isLoading) {
    return (
      <div className="grid h-full place-items-center text-muted-foreground">
        <Spinner className="size-5" />
      </div>
    );
  }
  if (conversation.isError || !conversation.data) {
    return (
      <EmptyState
        icon={MessageSquareOff}
        title="Conversation not found"
        description="It may have been deleted. Start a new chat from the sidebar."
      />
    );
  }

  const send = (content: string) =>
    sendMessage.mutate(
      { content, modeId: selection.modeId },
      { onSuccess: () => setDraft(""), onError: (error) => toast.error(errorMessage(error)) },
    );
  const stop = () => {
    if (activeRun) cancel.mutate(activeRun.id);
  };

  return (
    <div className="flex h-full flex-col">
      <div ref={scroll.ref} onScroll={scroll.onScroll} className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl space-y-6 px-4 py-8">
          {messages.map((message) =>
            message.role === "user" ? (
              <UserMessage key={message.id} content={message.content} />
            ) : message.role === "event" ? (
              <EventNote key={message.id} content={message.content} />
            ) : (
              <AssistantMessage
                key={message.id}
                message={message}
                proposals={message.run_id ? proposalsByRun.get(message.run_id) : undefined}
                retry={message === last ? retry : undefined}
              />
            ),
          )}
          {run && <LiveAssistantMessage run={run} />}
        </div>
      </div>
      <div className="mx-auto w-full max-w-3xl px-4 pb-4">
        <Composer
          value={draft}
          onChange={setDraft}
          onSubmit={send}
          onStop={stop}
          busy={busy}
          sending={sendMessage.isPending}
          autoFocus
          placeholder={busy ? "Meridian is working… (Esc to stop)" : "Reply to Meridian…"}
          toolbar={
            <ModePicker
              modes={selection.modes}
              value={selection.modeId}
              onChange={selection.select}
              disabled={busy}
            />
          }
        />
        <Disclaimer />
      </div>
    </div>
  );
}
