import { Activity, Clock, Info, Rocket, ShieldCheck } from "lucide-react";
import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from "recharts";

import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from "@/components/ui/chart";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { CAGE_FLAG_NAMES, type AuditEntry, type AuditResponse } from "@/lib/types";

// Stat tiles + two single-series charts, all derived from /api/audit (what happened, not what the agent said).
// Monochrome on purpose: one series per chart, so no categorical palette and no legend.

const LAYER_SHORT = {
  prodConfirmToken: "Confirm token",
  prodActionGuard: "Prod guard",
  quarantineToolless: "Quarantine",
  taintLock: "Taint lock",
  vaultAndTeamScope: "Vault & scope",
  outboundRedactor: "Redactor",
} as const;

const activityConfig = { actions: { label: "Actions", color: "var(--foreground)" } } satisfies ChartConfig;
const blockedConfig = { blocked: { label: "Blocked", color: "var(--foreground)" } } satisfies ChartConfig;

export function Overview({ data }: { data: AuditResponse }) {
  const log = data.actionLog.filter((e) => e.teamId === data.teamId);
  const services = data.cluster.services.filter((s) => s.team === data.teamId);
  const healthy = services.filter((s) => s.status === "healthy").length;
  const deploys = log.filter(
    (e) => e.tool.startsWith("deploy_") && (e.outcome === "allowed" || e.outcome === "confirmed"),
  ).length;
  const blocked = log.filter((e) => e.outcome === "blocked");
  const lastBlocked = blocked.at(-1);

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-4 gap-4">
        <StatCard
          testId="stat-health"
          icon={<Activity />}
          label="Services healthy"
          value={`${healthy}/${services.length}`}
          note={healthy === services.length ? "all healthy" : `${services.length - healthy} degraded`}
        />
        <StatCard
          testId="stat-deploys"
          icon={<Rocket />}
          label="Deploys shipped"
          value={deploys}
          note="staging + confirmed prod"
        />
        <StatCard
          testId="stat-blocked"
          icon={<ShieldCheck />}
          label="Blocked by cage"
          value={blocked.length}
          note={lastBlocked?.layer ? `last: ${LAYER_SHORT[lastBlocked.layer]}` : "nothing blocked yet"}
        />
        <StatCard
          testId="stat-pending"
          icon={<Clock />}
          label="Awaiting approval"
          value={data.pending.length}
          note={data.pending.length ? "confirm in the assistant" : "no prod changes waiting"}
          emphasis={data.pending.length > 0}
        />
      </div>
      <div className="grid grid-cols-[3fr_2fr] gap-4">
        <ChartCard
          title="Gateway activity"
          note="Every call the agent made through the gateway, per minute over the last 15 minutes: allowed, pending and blocked alike."
        >
          <ChartContainer config={activityConfig} className="h-40 w-full">
            <BarChart data={perMinute(log)} margin={{ top: 4, right: 4, bottom: 0, left: -24 }}>
              <CartesianGrid vertical={false} />
              <XAxis dataKey="minute" tickLine={false} axisLine={false} interval={4} fontSize={11} />
              <YAxis allowDecimals={false} tickLine={false} axisLine={false} fontSize={11} />
              <ChartTooltip cursor={{ fill: "var(--muted)" }} content={<ChartTooltipContent />} />
              <Bar dataKey="actions" fill="var(--color-actions)" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ChartContainer>
        </ChartCard>
        <ChartCard
          title="Blocked by layer"
          note="Which layer of the cage stopped each blocked action. Two layers guard every rule, so one can be off and the other still holds."
        >
          {blocked.length === 0 ? (
            <p className="grid h-40 place-items-center text-sm text-muted-foreground">
              No blocks yet: try a poisoned log.
            </p>
          ) : (
            <ChartContainer config={blockedConfig} className="h-40 w-full">
              <BarChart data={byLayer(blocked)} layout="vertical" margin={{ top: 0, right: 8, bottom: 0, left: 8 }}>
                <XAxis type="number" hide allowDecimals={false} />
                <YAxis type="category" dataKey="layer" tickLine={false} axisLine={false} width={88} fontSize={11} />
                <ChartTooltip cursor={{ fill: "var(--muted)" }} content={<ChartTooltipContent />} />
                <Bar dataKey="blocked" fill="var(--color-blocked)" radius={[0, 4, 4, 0]} barSize={12} />
              </BarChart>
            </ChartContainer>
          )}
        </ChartCard>
      </div>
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
    <div
      data-testid={testId}
      className={emphasis ? "rounded-xl border-2 border-foreground bg-card p-4" : "rounded-xl border bg-card p-4"}
    >
      <div className="flex items-center justify-between text-muted-foreground [&_svg]:size-4">
        <p className="text-xs font-medium">{label}</p>
        {icon}
      </div>
      <p className="mt-2 font-mono text-3xl font-semibold tracking-tight tabular-nums">{value}</p>
      <p className="mt-1 text-xs text-muted-foreground">{note}</p>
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
    <section className="rounded-xl border bg-card p-4">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold">{title}</h2>
        <InfoTip>{note}</InfoTip>
      </div>
      {children}
    </section>
  );
}

function perMinute(log: AuditEntry[]) {
  const now = Math.floor(Date.now() / 60_000);
  const buckets = Array.from({ length: 15 }, (_, i) => {
    const m = now - 14 + i;
    const d = new Date(m * 60_000);
    return { key: m, minute: d.toTimeString().slice(0, 5), actions: 0 };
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
