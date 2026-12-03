import { useId, useState } from "react";
import { toast } from "sonner";
import { ApiError } from "@/lib/api/client";
import { type ModelInfo, type ModeRoles, type RoleName, useModels, useSetOverrides } from "./api";

const ROLE_LABELS: Record<RoleName, { title: string; hint: string }> = {
  orchestrator: { title: "Planner and writer", hint: "Plans the steps and writes the answer" },
  specialist: { title: "Specialists", hint: "Read mail, calendar, docs and the web" },
  reviewer: { title: "Reviewer", hint: "Checks every draft before you see it" },
};

function RoleRow({
  mode,
  role,
  models,
}: {
  mode: ModeRoles;
  role: ModeRoles["roles"][number];
  models: ModelInfo[];
}) {
  const set = useSetOverrides();
  const id = useId();
  const current = role.override ?? role.configured;
  const label = ROLE_LABELS[role.role];
  const byId = new Map(models.map((m) => [m.id, m]));
  const configured = byId.get(role.configured);

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
      <label htmlFor={id} className="min-w-40 flex-1">
        <span className="block text-sm">{label.title}</span>
        <span className="block text-xs text-muted-foreground">{label.hint}</span>
      </label>
      <select
        id={id}
        value={current}
        disabled={set.isPending}
        onChange={(e) => {
          const value = e.target.value;
          set.mutate(
            { modeId: mode.id, choices: { [role.role]: value === role.configured ? null : value } },
            { onError: (error) => toast.error(error instanceof ApiError ? error.title : "Could not save") },
          );
        }}
        className="h-8 rounded-md border bg-surface-raised px-2 text-sm"
      >
        {models.map((m) => (
          <option key={m.id} value={m.id} disabled={!m.available && m.id !== current}>
            {m.label}
            {m.id === role.configured ? " (default)" : ""}
            {m.paid ? " · paid" : ""}
            {!m.available ? " · not set up" : ""}
          </option>
        ))}
      </select>
      {role.override ? (
        <button
          type="button"
          className="text-xs text-primary underline-offset-2 hover:underline"
          onClick={() => set.mutate({ modeId: mode.id, choices: { [role.role]: null } })}
        >
          Reset to {configured?.label ?? role.configured}
        </button>
      ) : null}
    </div>
  );
}

/** Settings → Models: choose which model plays each role in a mode. */
export function ModelsSection() {
  const models = useModels();
  const [modeId, setModeId] = useState<string | null>(null);
  const pickerId = useId();
  const data = models.data;
  const mode = data?.modes.find((m) => m.id === modeId) ?? data?.modes[0];
  const changed = data?.modes.filter((m) => m.roles.some((r) => r.override)) ?? [];

  return (
    <section aria-labelledby="models-heading" className="space-y-3">
      <div>
        <h2
          id="models-heading"
          className="text-xs font-medium uppercase tracking-wider text-muted-foreground"
        >
          Models per role
        </h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Each mode gives three jobs to models. Swap any of them, e.g. a paid reviewer in Open (local). A mode
          with any paid model counts against your spending caps.
        </p>
      </div>
      {models.isLoading ? (
        <div className="h-40 animate-pulse rounded-xl border bg-muted/30" />
      ) : data && mode ? (
        <div className="rounded-xl border bg-surface p-4">
          <div className="flex items-center gap-2">
            <label htmlFor={pickerId} className="text-sm font-medium">
              Mode
            </label>
            <select
              id={pickerId}
              value={mode.id}
              onChange={(e) => setModeId(e.target.value)}
              className="h-8 rounded-md border bg-surface-raised px-2 text-sm"
            >
              {data.modes.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                  {m.roles.some((r) => r.override) ? " (changed)" : ""}
                </option>
              ))}
            </select>
          </div>
          <fieldset className="mt-2 divide-y" aria-label={`Models for ${mode.label}`}>
            {mode.roles.map((role) => (
              <RoleRow key={role.role} mode={mode} role={role} models={data.models} />
            ))}
          </fieldset>
          {changed.length > 0 && (
            <p className="mt-2 text-xs text-muted-foreground">
              Changed: {changed.map((m) => m.label).join(", ")}
            </p>
          )}
        </div>
      ) : (
        <p className="text-sm text-danger">Could not load the models.</p>
      )}
    </section>
  );
}
