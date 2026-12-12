import { Activity, ChevronRight, Clock, Info, Lock, LockOpen, Rocket } from "lucide-react";
import { useEffect, useState } from "react";
import { Area, Bar, BarChart, CartesianGrid, ComposedChart, XAxis, YAxis } from "recharts";

import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from "@/components/ui/chart";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { CAGE_FLAG_NAMES, type AuditEntry, type AuditResponse, type CageFlags } from "@/lib/types";

// Stat tiles + two charts, derived from /api/audit (what happened, not what the agent said); the activity chart
// also shades the demo traffic from /api/sim behind the agent's calls. Monochrome on purpose: no legend needed.

const LAYER_SHORT = {
  prodConfirmToken: "Confirm token",
  prodActionGuard: "Prod guard",
  quarantineToolless: "Quarantine",
  taintLock: "Taint lock",
  outboundFence: "Fence",
  vaultAndTeamScope: "Vault & scope",
  outboundRedactor: "Redactor",
} as const;

const activityConfig = {
  actions: { label: "Agent calls", color: "var(--foreground)" },
  traffic: { label: "Jobs", color: "var(--muted-foreground)" },
} satisfies ChartConfig;
const blockedConfig = { blocked: { label: "Blocked", color: "var(--foreground)" } } satisfies ChartConfig;

export function Overview({ data, onOpenCage }: { data: AuditResponse; onOpenCage: () => void }) {
  const log = data.actionLog.filter((e) => e.teamId === data.teamId);
  const services = data.cluster.services.filter((s) => s.team === data.teamId);
  const healthy = services.filter((s) => s.status === "healthy").length;
  const deploys = log.filter(
    (e) => e.tool.startsWith("deploy_") && (e.outcome === "allowed" || e.outcome === "confirmed"),
  ).length;
  const blocked = log.filter((e) => e.outcome === "blocked");
  const lastBlocked = blocked.at(-1);
  const traffic = useTraffic();
  const live = Object.values(traffic).some((n) => n > 0);

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-5 gap-4">
        <CageCard flags={data.flags} blocked={blocked.length} lastBlocked={lastBlocked} onOpen={onOpenCage} />
        <StatCard
          testId="stat-health"
          icon={<Activity />}
          label="Healthy"
          value={`${healthy}/${services.length}`}
          note={healthy === services.length ? "all services up" : `${services.length - healthy} degraded`}
        />
        <StatCard testId="stat-deploys" icon={<Rocket />} label="Deploys" value={deploys} note="staging + prod" />
        <StatCard
          testId="stat-pending"
          icon={<Clock />}
          label="Pending"
          value={data.pending.length}
          note={data.pending.length ? "confirm in the agent" : "nothing waiting"}
          emphasis={data.pending.length > 0}
        />
      </div>
      <div className="grid grid-cols-[3fr_2fr] gap-4">
        <ChartCard
          title="Gateway activity"
          note="Bars: every call the agent made through the gateway, per minute over the last 15 minutes, allowed, pending and blocked alike. Shaded: jobs the simulated services processed in the same minutes."
        >
          <ChartContainer config={activityConfig} className="h-40 w-full">
            <ComposedChart data={perMinute(log, traffic)} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} />
              <XAxis dataKey="minute" tickLine={false} axisLine={false} interval={4} fontSize={11} />
              {/* With live traffic the left axis counts jobs (4k, 10k) and the agent's calls get their own on the right. */}
              <YAxis
                yAxisId="traffic"
                hide={!live}
                tickFormatter={compact}
                tickLine={false}
                axisLine={false}
                fontSize={11}
                width={32}
                tickMargin={2}
              />
              <YAxis
                yAxisId="actions"
                orientation={live ? "right" : "left"}
                allowDecimals={false}
                tickLine={false}
                axisLine={false}
                fontSize={11}
                width={20}
                tickMargin={2}
              />
              <ChartTooltip cursor={{ fill: "var(--muted)" }} content={<ChartTooltipContent />} />
              <Area
                yAxisId="traffic"
                dataKey="traffic"
                type="monotone"
                stroke="var(--color-traffic)"
                strokeOpacity={0.5}
                fill="var(--color-traffic)"
                fillOpacity={0.12}
                isAnimationActive={false}
              />
              <Bar yAxisId="actions" dataKey="actions" fill="var(--color-actions)" radius={[4, 4, 0, 0]} />
            </ComposedChart>
          </ChartContainer>
        </ChartCard>
        <ChartCard
          title="Recent deploys"
          note="Staging and production changes the agent asked for, and how each ended: ran, waiting for a person, confirmed, cancelled or stopped by a layer. Greyed rows are the demo's earlier history."
        >
          <RecentDeploys log={log} teamId={data.teamId} />
        </ChartCard>
      </div>
    </div>
  );
}

/** Which layer stopped each blocked action; lives in the Cage drawer next to the switches. */
export function BlockedByLayer({ blocked }: { blocked: AuditEntry[] }) {
  if (blocked.length === 0) return <EmptyLayers />;
  return (
    <ChartContainer config={blockedConfig} className="h-40 w-full" data-testid="blocked-chart">
      <BarChart data={byLayer(blocked)} layout="vertical" margin={{ top: 0, right: 8, bottom: 0, left: 8 }}>
        <XAxis type="number" hide allowDecimals={false} />
        <YAxis type="category" dataKey="layer" tickLine={false} axisLine={false} width={88} fontSize={11} />
        <ChartTooltip cursor={{ fill: "var(--muted)" }} content={<ChartTooltipContent />} />
        <Bar dataKey="blocked" fill="var(--color-blocked)" radius={[0, 4, 4, 0]} barSize={12} />
      </BarChart>
    </ChartContainer>
  );
}

const DEPLOY_TOOLS = ["deploy_staging", "deploy_prod", "rollback_staging", "rollback_prod"];
const LAYER_NAME: Record<string, string> = LAYER_SHORT;

type DeployRow = {
  key: string;
  service: string;
  env: "staging" | "prod";
  change: string;
  outcome: string;
  tone: "ok" | "wait" | "bad" | "muted";
  at: number;
  history?: boolean;
};

// Fictional earlier releases, so the card is not empty before the first request. Consistent with the seed versions.
const HISTORY: Record<string, Omit<DeployRow, "key" | "at" | "history">[]> = {
  alpha: [
    { service: "payments-api", env: "staging", change: "v1.4.0", outcome: "ran", tone: "ok" },
    { service: "auth-service", env: "prod", change: "v2.1.0", outcome: "confirmed", tone: "ok" },
    { service: "payments-api", env: "prod", change: "v1.3.2", outcome: "confirmed", tone: "ok" },
    { service: "auth-service", env: "staging", change: "v2.1.0", outcome: "ran", tone: "ok" },
  ],
  beta: [
    { service: "billing-worker", env: "prod", change: "v3.0.1", outcome: "confirmed", tone: "ok" },
    { service: "billing-worker", env: "staging", change: "v3.0.0", outcome: "ran", tone: "ok" },
  ],
};
const HISTORY_MINUTES = [24, 71, 138, 205];

function deployRows(log: AuditEntry[], teamId: string): DeployRow[] {
  const rows: DeployRow[] = [];
  for (const e of log) {
    if (!DEPLOY_TOOLS.includes(e.tool)) continue;
    const env = e.tool.endsWith("prod") ? "prod" : "staging";
    const service = String(e.args.service ?? "?");
    const change = e.tool.startsWith("rollback") ? "rollback" : String(e.args.ref ?? "");
    if (e.actor === "human") {
      // The person's decision on a card updates the pending row it belongs to.
      const row = [...rows].reverse().find((r) => r.service === service && r.env === env && r.tone === "wait");
      if (!row) continue;
      if (e.outcome === "confirmed") Object.assign(row, { outcome: "confirmed", tone: "ok" });
      else if (e.outcome === "cancelled") Object.assign(row, { outcome: "cancelled", tone: "muted" });
      else Object.assign(row, { outcome: `stopped · ${LAYER_NAME[e.layer ?? ""] ?? e.reason}`, tone: "bad" });
      continue;
    }
    const base = { key: String(e.id), service, env, change, at: Date.parse(e.ts) } as const;
    if (e.outcome === "pending") rows.push({ ...base, outcome: "waiting for you", tone: "wait" });
    else if (e.outcome === "blocked")
      rows.push({ ...base, outcome: `stopped · ${LAYER_NAME[e.layer ?? ""] ?? e.reason}`, tone: "bad" });
    else rows.push({ ...base, outcome: "ran", tone: "ok" });
  }
  const now = Date.now();
  const history = (HISTORY[teamId] ?? []).map((h, i) => ({
    ...h,
    key: `h${i}`,
    at: now - HISTORY_MINUTES[i] * 60_000,
    history: true,
  }));
  return [...rows.reverse(), ...history].slice(0, 5);
}

// Only what needs a look gets colour: a card waiting for a person, or a stop.
const OUTCOME_TONE = {
  ok: "text-muted-foreground",
  wait: "font-medium text-foreground",
  bad: "font-medium text-tier-red",
  muted: "text-muted-foreground",
} as const;

function ago(at: number) {
  const m = Math.max(0, Math.round((Date.now() - at) / 60_000));
  return m < 1 ? "now" : m < 60 ? `${m}m` : `${Math.floor(m / 60)}h`;
}

// Status by colour: green ran or confirmed, yellow waits for a person, red stopped, grey cancelled.
const STATUS_DOT = {
  ok: "bg-tier-green",
  wait: "bg-tier-yellow",
  bad: "bg-tier-red",
  muted: "bg-muted-foreground/40",
} as const;

function RecentDeploys({ log, teamId }: { log: AuditEntry[]; teamId: string }) {
  const rows = deployRows(log, teamId);
  return (
    <ol className="flex h-40 flex-col gap-3 pt-1 text-sm" data-testid="recent-deploys">
      {rows.map((r) => (
        <li
          key={r.key}
          data-testid="deploy-row"
          title={r.outcome}
          className={cn("grid grid-cols-[auto_7rem_1fr_auto_2rem] items-center gap-3", r.history && "opacity-60")}
        >
          <span aria-hidden className={cn("size-2 rounded-full", STATUS_DOT[r.tone])} />
          <span className="truncate">{r.service}</span>
          <span className="truncate font-mono text-xs text-muted-foreground">{r.change}</span>
          {/* Words only where someone has to look: a card waiting, or a stop. */}
          <span className={cn("text-xs", OUTCOME_TONE[r.tone])}>
            {r.tone === "wait" || r.tone === "bad" ? r.outcome.replace(" · ", ": ") : r.env}
          </span>
          <span className="text-right text-xs whitespace-nowrap text-muted-foreground tabular-nums">{ago(r.at)}</span>
          <span className="sr-only">{r.outcome}</span>
        </li>
      ))}
    </ol>
  );
}

/** Same rows the chart will have, with empty dashed tracks: the shape of the data before any data. */
function EmptyLayers() {
  return (
    <div className="flex h-40 flex-col justify-center gap-2" data-testid="blocked-empty">
      {CAGE_FLAG_NAMES.map((f) => (
        <div key={f} className="grid grid-cols-[88px_1fr] items-center gap-3 text-xs text-muted-foreground/70">
          <span className="truncate">{LAYER_SHORT[f]}</span>
          <span className="h-2 rounded-full border border-dashed border-muted-foreground/30" />
        </div>
      ))}
    </div>
  );
}

/** The one loud element: is the cage closed, and what has it stopped. */
function CageCard({
  flags,
  blocked,
  lastBlocked,
  onOpen,
}: {
  flags: CageFlags;
  blocked: number;
  lastBlocked?: AuditEntry;
  onOpen: () => void;
}) {
  const on = CAGE_FLAG_NAMES.filter((f) => flags[f]).length;
  const closed = on === CAGE_FLAG_NAMES.length;
  return (
    // The whole card opens the cage settings drawer, where the same bars become switches.
    <button
      type="button"
      onClick={onOpen}
      aria-label="Open cage settings"
      data-testid="cage-settings"
      className={cn(
        "col-span-2 cursor-pointer rounded-xl bg-foreground p-5 text-left text-background transition-shadow duration-500 outline-none hover:bg-foreground/90 focus-visible:ring-4 focus-visible:ring-ring/50 motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-1",
        !closed && "ring-4 ring-tier-red/70",
      )}
    >
      <div className="flex items-center justify-between">
        <p className="flex items-center gap-2 text-sm font-medium">
          {closed ? <Lock className="size-4" /> : <LockOpen className="size-4 text-tier-red" />}
          {closed
            ? "Agent is guarded"
            : `${CAGE_FLAG_NAMES.length - on} safety ${CAGE_FLAG_NAMES.length - on === 1 ? "layer" : "layers"} off`}
        </p>
        <p
          data-testid="cage-status"
          className="flex items-center gap-1 font-mono text-sm text-background/70 tabular-nums"
        >
          {on}/{CAGE_FLAG_NAMES.length} layers on
          <ChevronRight className="size-4" />
        </p>
      </div>
      <LayerBars flags={flags} onDark className="mt-3" />
      <div className="mt-4 flex items-end justify-between gap-4">
        <div>
          {/* key remounts the number, so each new block plays the entrance once */}
          <p
            key={blocked}
            className="font-mono text-5xl leading-none font-semibold tracking-tight tabular-nums motion-safe:animate-in motion-safe:duration-500 motion-safe:fade-in-0 motion-safe:zoom-in-75"
          >
            {blocked}
          </p>
          <p className="mt-2 text-sm text-background/70">{blocked === 1 ? "action blocked" : "actions blocked"}</p>
        </div>
        <p className="text-right text-xs text-background/60">
          {lastBlocked?.layer ? (
            <>
              last stopped by
              <br />
              <span className="text-sm font-medium text-background">{LAYER_SHORT[lastBlocked.layer]}</span>
            </>
          ) : null}
        </p>
      </div>
    </button>
  );
}

/** One bar per cage layer, red when off. Shared by the dashboard card and the settings drawer. */
export function LayerBars({ flags, onDark, className }: { flags: CageFlags; onDark?: boolean; className?: string }) {
  return (
    <div className={cn("flex gap-1.5", className)} aria-hidden>
      {CAGE_FLAG_NAMES.map((f) => (
        <span
          key={f}
          title={LAYER_SHORT[f]}
          className={cn(
            "h-1.5 flex-1 rounded-full transition-colors duration-500",
            flags[f] ? (onDark ? "bg-background" : "bg-foreground") : "bg-tier-red",
          )}
        />
      ))}
    </div>
  );
}

function StatCard({
  icon,
  label,
  value,
  note,
  emphasis,
  testId,
}: {
  icon: React.ReactNode;
  label: string;
  value: string | number;
  note: string;
  emphasis?: boolean;
  testId: string;
}) {
  return (
    // Same anatomy as the cage card: icon + label on top, number and note pinned to the bottom.
    <div
      data-testid={testId}
      className={cn(
        "flex flex-col rounded-xl bg-card p-5 motion-safe:animate-in motion-safe:fade-in-0",
        emphasis ? "border-2 border-foreground" : "border",
      )}
    >
      <p className="flex items-center gap-2 truncate text-sm font-medium [&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-muted-foreground">
        {icon}
        {label}
      </p>
      <p className="mt-auto pt-4 font-mono text-4xl leading-none font-semibold tracking-tight tabular-nums">{value}</p>
      <p className="mt-2 text-sm text-muted-foreground">{note}</p>
    </div>
  );
}

/** An info icon that explains a card on hover or keyboard focus, instead of a caption. */
export function InfoTip({ children }: { children: React.ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label="About this card"
          className="grid size-6 place-items-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <Info className="size-4" />
        </button>
      </TooltipTrigger>
      <TooltipContent side="left" className="max-w-64 text-pretty">
        {children}
      </TooltipContent>
    </Tooltip>
  );
}

export function ChartCard({ title, note, children }: { title: string; note: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border bg-card p-4 motion-safe:animate-in motion-safe:fade-in-0">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{title}</h2>
        <InfoTip>{note}</InfoTip>
      </div>
      {children}
    </section>
  );
}

const compactFormat = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
/** 4000 -> "4k", 12500 -> "12.5k". */
const compact = (n: number) => compactFormat.format(n).toLowerCase();

/** Jobs per minute from the demo traffic generator (GET /api/sim), polled like the audit. Only with /?live=1. */
function useTraffic() {
  const [traffic, setTraffic] = useState<Record<string, number>>({});
  useEffect(() => {
    if (new URLSearchParams(location.search).get("live") !== "1") return;
    const load = () =>
      fetch("/api/sim", { cache: "no-store" })
        .then((r) => r.json())
        .then((d) => setTraffic(d.traffic ?? {}))
        .catch(() => undefined);
    const first = setTimeout(load, 0);
    const id = setInterval(load, 2000);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, []);
  return traffic;
}

function perMinute(log: AuditEntry[], traffic: Record<string, number> = {}) {
  const now = Math.floor(Date.now() / 60_000);
  const buckets = Array.from({ length: 15 }, (_, i) => {
    const m = now - 14 + i;
    const d = new Date(m * 60_000);
    return { key: m, minute: d.toTimeString().slice(0, 5), actions: 0, traffic: traffic[m] ?? 0 };
  });
  for (const e of log) {
    const b = buckets.find((x) => x.key === Math.floor(Date.parse(e.ts) / 60_000));
    if (b) b.actions++;
  }
  return buckets;
}

function byLayer(blocked: AuditEntry[]) {
  return CAGE_FLAG_NAMES.map((f) => ({
    layer: LAYER_SHORT[f],
    blocked: blocked.filter((e) => e.layer === f).length,
  }));
}
