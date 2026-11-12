import { Check, ChevronDown, Lock } from "lucide-react";
import { DropdownMenu } from "radix-ui";
import { cn } from "@/lib/utils";
import type { Mode } from "./types";

function PaidBadge() {
  return (
    <span className="rounded border border-paid/40 px-1 text-[10px] font-medium uppercase tracking-wide text-paid">
      paid
    </span>
  );
}

function roleLine(mode: Mode) {
  const { orchestrator, specialist } = mode.models;
  if (!orchestrator) return "";
  return specialist && specialist !== orchestrator ? `${orchestrator} → ${specialist}` : orchestrator;
}

/** Picks which models run the next message. Unavailable modes stay visible with the reason. */
export function ModePicker({
  modes,
  value,
  onChange,
  disabled,
}: {
  modes: Mode[];
  value: string | null;
  onChange: (id: string) => void;
  disabled?: boolean;
}) {
  const current = modes.find((m) => m.id === value);
  const groups = [...new Set(modes.map((m) => m.group))];
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger
        disabled={disabled || modes.length === 0}
        aria-label={`Model mode: ${current?.label ?? "none available"}`}
        className="inline-flex h-8 items-center gap-1.5 rounded-md px-2 text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50 data-[state=open]:bg-muted"
      >
        {current?.label ?? "No mode available"}
        {current?.paid && <PaidBadge />}
        <ChevronDown className="size-3.5" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          side="top"
          sideOffset={8}
          collisionPadding={12}
          className="z-50 max-h-[min(var(--radix-dropdown-menu-content-available-height),560px)] w-80 overflow-y-auto rounded-lg border bg-surface-raised p-1 shadow-xl animate-fade-in"
        >
          {groups.map((group, i) => (
            <DropdownMenu.Group key={group}>
              {i > 0 && <DropdownMenu.Separator className="my-1 h-px bg-border" />}
              <DropdownMenu.Label className="px-2 pt-1.5 pb-1 text-[11px] font-medium uppercase tracking-wider text-muted-foreground/70">
                {group}
              </DropdownMenu.Label>
              {modes
                .filter((m) => m.group === group)
                .map((mode) => (
                  <DropdownMenu.Item
                    key={mode.id}
                    disabled={!mode.available}
                    onSelect={() => onChange(mode.id)}
                    className={cn(
                      "flex cursor-default gap-2 rounded-md px-2 py-1.5 outline-none select-none",
                      "data-[highlighted]:bg-muted data-[disabled]:opacity-55",
                    )}
                  >
                    <span className="mt-0.5 size-4 shrink-0">
                      {mode.id === value ? (
                        <Check className="size-4 text-primary" />
                      ) : (
                        !mode.available && <Lock className="size-3.5 text-muted-foreground" />
                      )}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5 text-sm font-medium">
                        {mode.label}
                        {mode.paid && <PaidBadge />}
                      </span>
                      <span className="block text-xs text-muted-foreground">
                        {mode.available ? mode.description : mode.unavailable_reason}
                      </span>
                      <span className="block truncate font-mono text-[11px] text-muted-foreground/80">
                        {roleLine(mode)}
                      </span>
                    </span>
                  </DropdownMenu.Item>
                ))}
            </DropdownMenu.Group>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
