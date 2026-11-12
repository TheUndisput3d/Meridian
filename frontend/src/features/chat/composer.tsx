import { ArrowUp, Square } from "lucide-react";
import { type KeyboardEvent, type ReactNode, useEffect, useRef } from "react";
import { Button } from "@/components/ui/button";

export function Composer({
  value,
  onChange,
  onSubmit,
  onStop,
  busy = false,
  sending = false,
  toolbar,
  placeholder = "Ask Meridian to read, schedule, draft or find something…",
  autoFocus = false,
}: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: (text: string) => void;
  onStop?: () => void;
  /** A run is in progress: show Stop instead of Send. */
  busy?: boolean;
  sending?: boolean;
  toolbar?: ReactNode;
  placeholder?: string;
  autoFocus?: boolean;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const text = value.trim();
  const canSend = !!text && !busy && !sending;

  useEffect(() => {
    if (autoFocus) ref.current?.focus();
  }, [autoFocus]);

  const submit = () => {
    if (canSend) onSubmit(text);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    } else if (event.key === "Escape" && busy) {
      onStop?.();
    }
  };

  return (
    <form
      className="rounded-xl border bg-surface shadow-sm transition-colors focus-within:border-ring/60"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <label htmlFor="composer" className="sr-only">
        Message
      </label>
      <textarea
        id="composer"
        ref={ref}
        rows={1}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder={placeholder}
        className="block max-h-60 min-h-12 w-full resize-none bg-transparent px-4 pt-3 pb-1 text-[15px] leading-relaxed outline-none field-sizing-content placeholder:text-muted-foreground/70"
      />
      <div className="flex items-center gap-2 px-2 pb-2">
        <div className="min-w-0 flex-1">{toolbar}</div>
        {busy ? (
          <Button
            type="button"
            size="icon"
            variant="secondary"
            className="size-8"
            aria-label="Stop"
            onClick={onStop}
          >
            <Square className="fill-current" />
          </Button>
        ) : (
          <Button
            type="submit"
            size="icon"
            className="size-8 rounded-lg"
            aria-label="Send message"
            disabled={!canSend}
          >
            <ArrowUp />
          </Button>
        )}
      </div>
    </form>
  );
}
