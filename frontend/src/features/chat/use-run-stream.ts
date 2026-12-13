import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { actionKeys } from "@/features/actions/api";
import type { Proposal } from "@/features/actions/types";
import { applyRunEvent, initialRunState, RUN_EVENT_TYPES, type RunState, TERMINAL_EVENTS } from "./run-state";

/**
 * Follows a run's event stream (SSE). The server replays the run from its first event, so
 * reconnecting or opening the page mid-run always shows the full picture.
 */
export function useRunStream(runId: string | undefined, onTerminal?: (state: RunState) => void) {
  const qc = useQueryClient();
  const [state, setState] = useState<RunState>(initialRunState);
  const onTerminalRef = useRef(onTerminal);
  useEffect(() => {
    onTerminalRef.current = onTerminal;
  });

  useEffect(() => {
    if (!runId) return;
    let current = initialRunState;
    setState(current);
    const source = new EventSource(`/api/runs/${runId}/events`);
    let done = false;
    for (const type of RUN_EVENT_TYPES) {
      source.addEventListener(type, (event) => {
        let data: Record<string, unknown> = {};
        try {
          data = JSON.parse((event as MessageEvent<string>).data) ?? {};
        } catch {
          // Ignore malformed payloads rather than breaking the stream.
        }
        if (type === "proposal.updated" && typeof data.id === "string") {
          // The card may belong to an earlier turn, which is drawn from its own cached copy.
          qc.setQueryData<Proposal>(actionKeys.proposal(data.id), (old) =>
            old ? { ...old, ...(data as Partial<Proposal>) } : old,
          );
        }
        current = applyRunEvent(current, type, data);
        setState(current);
        if (TERMINAL_EVENTS.has(type)) {
          done = true;
          source.close();
          onTerminalRef.current?.(current);
        }
      });
    }
    source.onerror = () => {
      // The browser reconnects on its own (resuming from Last-Event-ID) unless the server refused.
      if (!done && source.readyState === EventSource.CLOSED) {
        current = {
          ...current,
          phase: "failed",
          error: { message: "Lost connection to the run.", kind: null },
        };
        setState(current);
      }
    };
    return () => source.close();
  }, [runId, qc]);

  return runId ? state : undefined;
}
