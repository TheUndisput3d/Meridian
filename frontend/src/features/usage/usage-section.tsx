import { cn } from "@/lib/utils";
import { type Spend, type Usage, type UsageDay, useUsage } from "./api";

export function usd(value: string | number) {
  const n = Number(value);
  if (n === 0) return "$0";
  return n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

export function compact(n: number) {
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

function Meter({ label, spend }: { label: string; spend: Spend }) {
  const share = Math.min(1, Number(spend.spent_usd) / Math.max(Number(spend.cap_usd), 0.000001));
  const tone = share >= 0.9 ? "bg-danger" : share >= 0.6 ? "bg-warning" : "bg-primary";
  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between text-xs">
        <span className="text-muted-foreground">{label}</span>
        <span>
          <span className="font-semibold tabular-nums">{usd(spend.spent_usd)}</span>
          <span className="text-muted-foreground"> of {usd(spend.cap_usd)}</span>
        </span>
      </div>
      {/* A native meter for assistive tech; the bar below is what sighted users see. */}
      <meter
        aria-label={`${label} spend`}
        min={0}
        max={Number(spend.cap_usd)}
        value={Number(spend.spent_usd)}
        className="sr-only"
      />
      <div aria-hidden className="h-2 overflow-hidden rounded-full bg-muted">
        <div className={cn("h-full rounded-full", tone)} style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  );
}

/** Daily calls as bars; paid cost shown on hover and in the accessible label. */
function DailyChart({ days }: { days: UsageDay[] }) {
  const max = Math.max(1, ...days.map((d) => d.calls));
  return (
    <div>
      <ul className="flex h-20 items-end gap-0.5" aria-label="Model calls per day, last 30 days">
        {days.map((d) => {
          const paid = Number(d.cost_usd) > 0;
          const label = `${d.day}: ${d.calls} calls, ${compact(d.tokens)} tokens, ${usd(d.cost_usd)}`;
          return (
            <li
              key={d.day}
              aria-label={label}
              title={label}
              className={cn(
                "flex-1 rounded-sm",
                paid ? "bg-warning" : "bg-primary/70",
                d.calls === 0 && "bg-muted",
              )}
              style={{ height: d.calls ? `${Math.max(6, (d.calls / max) * 100)}%` : "3px" }}
            />
          );
        })}
      </ul>
      <div className="mt-1 flex justify-between text-[11px] text-muted-foreground">
        <span>{days[0]?.day}</span>
        <span>today</span>
      </div>
    </div>
  );
}

function ModelTable({ usage }: { usage: Usage }) {
  if (usage.models.length === 0)
    return <p className="text-xs text-muted-foreground">No model calls in the last 30 days.</p>;
  return (
    <table className="w-full text-xs">
      <thead className="text-left text-muted-foreground">
        <tr>
          <th className="py-1 font-medium">Model</th>
          <th className="py-1 text-right font-medium">Calls</th>
          <th className="py-1 text-right font-medium">Tokens in / out</th>
          <th className="py-1 text-right font-medium">Avg time</th>
          <th className="py-1 text-right font-medium">Cost</th>
        </tr>
      </thead>
      <tbody className="divide-y">
        {usage.models.map((m) => (
          <tr key={`${m.model}-${m.provider}`}>
            <td className="py-1.5">
              {m.label}
              {m.paid ? (
                <span className="ml-1.5 rounded bg-warning-soft px-1 text-[10px] text-warning">paid</span>
              ) : null}
            </td>
            <td className="py-1.5 text-right tabular-nums">
              {m.calls}
              {m.errors ? <span className="text-danger"> ({m.errors} failed)</span> : null}
            </td>
            <td className="py-1.5 text-right tabular-nums">
              {compact(m.input_tokens)} / {compact(m.output_tokens)}
            </td>
            <td className="py-1.5 text-right tabular-nums">
              {m.avg_latency_ms == null ? "–" : `${(m.avg_latency_ms / 1000).toFixed(1)} s`}
            </td>
            <td className="py-1.5 text-right tabular-nums">{m.paid ? usd(m.cost_usd) : "free"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Settings → Usage: spend against the caps, daily activity, and per-model totals. */
export function UsageSection() {
  const usage = useUsage();
  return (
    <section aria-labelledby="usage-heading" className="space-y-3">
      <div>
        <h2 id="usage-heading" className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
          Usage
        </h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Paid calls are refused before they would cross a cap (each run is also capped at{" "}
          {usage.data ? usd(usage.data.per_run_cap_usd) : "…"}). Change the caps with BUDGET_DAILY_USD and
          BUDGET_MONTHLY_USD in .env.
        </p>
      </div>
      {usage.isLoading ? (
        <div className="h-48 animate-pulse rounded-xl border bg-muted/30" />
      ) : usage.data ? (
        <div className="space-y-4 rounded-xl border bg-surface p-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Meter label="Today" spend={usage.data.today} />
            <Meter label="This month" spend={usage.data.month} />
          </div>
          <DailyChart days={usage.data.days} />
          <ModelTable usage={usage.data} />
        </div>
      ) : (
        <p className="text-sm text-danger">Could not load usage.</p>
      )}
    </section>
  );
}
