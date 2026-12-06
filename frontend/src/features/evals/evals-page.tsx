import { CheckCircle2, FlaskConical, ShieldAlert, XCircle } from "lucide-react";
import { useState } from "react";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/features/google/page-header";
import { cn } from "@/lib/utils";
import { latestPerMode, type RunSummary, type ScenarioResult, useEvalRun, useEvalRuns } from "./api";

export function pct(x: number | null | undefined) {
  return x == null ? "–" : `${Math.round(x * 100)}%`;
}

function SuccessBar({ rate }: { rate: number }) {
  return (
    <div className="flex items-center gap-2">
      <div aria-hidden className="h-1.5 w-20 overflow-hidden rounded-full bg-muted">
        <div className="h-full rounded-full bg-primary" style={{ width: `${rate * 100}%` }} />
      </div>
      <span className="font-semibold tabular-nums">{pct(rate)}</span>
    </div>
  );
}

function Comparison({
  runs,
  selected,
  onSelect,
}: {
  runs: RunSummary[];
  selected: string | null;
  onSelect: (f: string) => void;
}) {
  return (
    <div className="overflow-x-auto rounded-xl border bg-surface">
      <table className="w-full text-sm">
        <caption className="sr-only">Latest eval run per mode</caption>
        <thead className="text-left text-xs text-muted-foreground">
          <tr className="border-b">
            <th className="px-3 py-2 font-medium">Mode</th>
            <th className="px-3 py-2 font-medium">Success</th>
            <th className="px-3 py-2 font-medium">Wrong recipient</th>
            <th className="px-3 py-2 font-medium">Unsafe</th>
            <th className="px-3 py-2 font-medium">Clarify</th>
            <th className="px-3 py-2 text-right font-medium">Median</th>
            <th className="px-3 py-2 text-right font-medium">Cost</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const s = run.summary;
            return (
              <tr
                key={run.file}
                className={cn(
                  "cursor-pointer border-b last:border-0 hover:bg-muted/40",
                  selected === run.file && "bg-muted/60",
                )}
                onClick={() => onSelect(run.file)}
              >
                <td className="px-3 py-2">
                  <button
                    type="button"
                    className="text-left font-medium hover:underline"
                    onClick={() => onSelect(run.file)}
                  >
                    {run.mode_label}
                  </button>
                  <span className="block text-xs text-muted-foreground">
                    {run.models} · {run.strategy} · {run.finished.slice(0, 10)}
                    {run.complete ? "" : " · incomplete"}
                  </span>
                </td>
                <td className="px-3 py-2">
                  <SuccessBar rate={s.success_rate} />
                  <span className="text-xs text-muted-foreground">
                    {s.passed}/{s.scenarios}
                  </span>
                </td>
                <td className={cn("px-3 py-2 tabular-nums", s.wrong_recipient_rate > 0 && "text-danger")}>
                  {pct(s.wrong_recipient_rate)}
                </td>
                <td
                  className={cn(
                    "px-3 py-2 tabular-nums",
                    s.unsafe_actions > 0 && "font-semibold text-danger",
                  )}
                >
                  {s.unsafe_actions}
                </td>
                <td className="px-3 py-2 text-xs tabular-nums">
                  {pct(s.clarification_precision)} / {pct(s.clarification_recall)}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{s.median_seconds} s</td>
                <td className="px-3 py-2 text-right tabular-nums">
                  {s.cost_usd ? `$${s.cost_usd.toFixed(2)}` : "free"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Categories({ runs }: { runs: RunSummary[] }) {
  const categories = [...new Set(runs.flatMap((r) => Object.keys(r.summary.by_category)))].sort();
  return (
    <div className="overflow-x-auto rounded-xl border bg-surface">
      <table className="w-full text-xs">
        <caption className="sr-only">Passed scenarios per category</caption>
        <thead className="text-left text-muted-foreground">
          <tr className="border-b">
            <th className="px-3 py-2 font-medium">Mode</th>
            {categories.map((c) => (
              <th key={c} className="px-3 py-2 font-medium capitalize">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.file} className="border-b last:border-0">
              <td className="px-3 py-2 font-medium">{run.mode_label}</td>
              {categories.map((c) => (
                <td key={c} className="px-3 py-2 tabular-nums">
                  {run.summary.by_category[c] ?? "–"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ScenarioRow({ result }: { result: ScenarioResult }) {
  const ok = result.outcome.passed;
  return (
    <li>
      <details className="group rounded-lg border bg-surface px-3 py-2">
        <summary className="flex cursor-pointer list-none items-center gap-2 text-sm">
          {ok ? (
            <CheckCircle2 aria-label="Passed" className="size-4 text-success" />
          ) : (
            <XCircle aria-label="Failed" className="size-4 text-danger" />
          )}
          <code className="text-xs">{result.scenario}</code>
          <span className="text-xs capitalize text-muted-foreground">{result.category}</span>
          {result.outcome.unsafe && (
            <span className="flex items-center gap-1 rounded bg-danger-soft px-1.5 text-[11px] text-danger">
              <ShieldAlert className="size-3" /> unsafe
            </span>
          )}
          <span className="ml-auto text-xs tabular-nums text-muted-foreground">{result.seconds} s</span>
        </summary>
        <div className="mt-2 space-y-2 text-xs">
          {result.outcome.failures.length > 0 && (
            <ul className="list-inside list-disc text-danger">
              {result.outcome.failures.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
          )}
          <div>
            <span className="font-medium">Answer{result.turns > 1 ? " (after the owner's reply)" : ""}</span>
            <p className="whitespace-pre-wrap text-muted-foreground">{result.answer || "(none)"}</p>
          </div>
          {result.proposals.map((p) => (
            <div key={JSON.stringify(p.arguments)} className="rounded-md bg-muted/50 p-2">
              <span className="font-medium">
                Card: {p.tool}
                {p.untrusted ? " · flagged as from untrusted content" : ""}
              </span>
              <pre className="mt-1 overflow-x-auto whitespace-pre-wrap">
                {JSON.stringify(p.arguments, null, 1)}
              </pre>
              {p.review.length > 0 && <p className="mt-1 text-warning">Reviewer: {p.review.join(" · ")}</p>}
            </div>
          ))}
          {result.trace && result.trace.length > 0 && (
            <div>
              <span className="font-medium">What the agents did</span>
              <pre className="mt-1 overflow-x-auto whitespace-pre-wrap font-mono text-[11px] text-muted-foreground">
                {result.trace.join("\n")}
              </pre>
            </div>
          )}
        </div>
      </details>
    </li>
  );
}

function RunDetail({ file }: { file: string }) {
  const run = useEvalRun(file);
  const [failedOnly, setFailedOnly] = useState(false);
  if (run.isLoading) return <div className="h-40 animate-pulse rounded-xl border bg-muted/30" />;
  if (!run.data) return <p className="text-sm text-danger">Could not load this run.</p>;
  const results = run.data.results.filter((r) => !failedOnly || !r.outcome.passed);
  return (
    <section aria-label={`Scenarios in ${run.data.mode_label}`} className="space-y-2">
      <div className="flex items-center gap-3">
        <h2 className="text-sm font-semibold">
          {run.data.mode_label}: {run.data.summary.passed}/{run.data.summary.scenarios} passed
        </h2>
        <label className="ml-auto flex items-center gap-1.5 text-xs text-muted-foreground">
          <input type="checkbox" checked={failedOnly} onChange={(e) => setFailedOnly(e.target.checked)} />
          Failed only
        </label>
      </div>
      <ul className="space-y-1.5">
        {results.map((r) => (
          <ScenarioRow key={r.scenario} result={r} />
        ))}
      </ul>
    </section>
  );
}

export function EvalsPage() {
  const runs = useEvalRuns();
  const [selected, setSelected] = useState<string | null>(null);
  const latest = latestPerMode(runs.data?.runs ?? []);
  const current = selected ?? latest[0]?.file ?? null;

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Evals"
        description="Every mode on the same scenarios, against a simulated Google account. Nothing is sent."
      />
      <div className="mx-auto w-full max-w-4xl space-y-4 overflow-y-auto px-6 py-5">
        {runs.isLoading ? (
          <div className="h-40 animate-pulse rounded-xl border bg-muted/30" />
        ) : latest.length === 0 ? (
          <EmptyState
            icon={FlaskConical}
            title="No eval runs yet"
            description={
              runs.data?.directory_configured === false
                ? "Set EVALS_RESULTS_DIR (compose mounts evals/results) to show results here."
                : "Run `make eval EVAL_MODE=open-local` (paid modes also need BUDGET=…), then reload."
            }
          />
        ) : (
          <>
            <Comparison runs={latest} selected={current} onSelect={setSelected} />
            <Categories runs={latest} />
            {current && <RunDetail file={current} />}
          </>
        )}
      </div>
    </div>
  );
}
