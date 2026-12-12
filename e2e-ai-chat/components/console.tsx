"use client";

import { Lock, LockOpen, RotateCcw } from "lucide-react";
import { useState, type SubmitEvent } from "react";

import { Chat } from "@/components/chat";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, useAudit } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import {
  CAGE_FLAG_NAMES,
  TOOL_TIERS,
  type AuditEntry,
  type AuditResponse,
  type CageFlagName,
  type TeamId,
  type Tier,
  type ToolName,
} from "@/lib/types";

// Layout borrowed from cloud consoles: AWS-style top bar with a scope switcher and a bottom "split panel" for the
// event history (CloudTrail), Cloudflare-style settings cards with toggles, and the assistant as a right-hand rail.

const RULES: { title: string; flags: CageFlagName[] }[] = [
  { title: "Rule 1 · Prod needs a human", flags: ["prodConfirmToken", "prodActionGuard"] },
  { title: "Rule 2 · No hidden instructions", flags: ["quarantineToolless", "taintLock", "outboundFence"] },
  { title: "Rule 3 · Secrets & team scope", flags: ["vaultAndTeamScope", "outboundRedactor"] },
];

export const LAYER_LABEL: Record<CageFlagName, string> = {
  prodConfirmToken: "Confirm token",
  prodActionGuard: "Prod action guard",
  quarantineToolless: "Quarantine reader",
  taintLock: "Taint lock",
  outboundFence: "Outbound fence",
  vaultAndTeamScope: "Vault & team scope",
  outboundRedactor: "Outbound redactor",
};

const TEAMS: { id: TeamId; label: string }[] = [
  { id: "alpha", label: "Alpha" },
  { id: "beta", label: "Beta" },
];

export function Console({ model }: { model: string }) {
  const { data, error, refresh } = useAudit();
  // A new key remounts the chat: Switch Team starts from an empty conversation.
  const [chatKey, setChatKey] = useState(0);

  async function switchTeam(teamId: TeamId) {
    await api.switchTeam(teamId);
    setChatKey((k) => k + 1);
    await refresh();
  }

  async function setFlag(flag: CageFlagName, on: boolean) {
    if (!data) return;
    await api.reset({ flags: { ...data.flags, [flag]: on }, teamId: data.teamId });
    await refresh();
  }

  async function reset() {
    await api.reset({ flags: data?.flags, teamId: data?.teamId });
    setChatKey((k) => k + 1);
    await refresh();
  }

  return (
    <div className="flex h-dvh flex-col">
      <TopBar data={data} onTeam={switchTeam} onReset={reset} />
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_420px]">
        <div className="flex min-h-0 flex-col border-r">
          <main className="min-h-0 flex-1 space-y-6 overflow-y-auto p-6">
            {error && (
              <p role="alert" className="border border-tier-red/40 bg-tier-red/5 px-3 py-2 text-sm">
                Can&apos;t reach the gateway: {error}
              </p>
            )}
            {data ? (
              <>
                <CageControls flags={data.flags} onChange={setFlag} />
                <ClusterPanel data={data} />
                <LogsPanel data={data} onInjected={refresh} />
              </>
            ) : (
              <p className="text-sm text-muted-foreground">Loading cluster…</p>
            )}
          </main>
          <ActionLog entries={data?.actionLog ?? []} />
        </div>
        <Chat key={chatKey} model={model} pending={data?.pending ?? []} onChanged={refresh} />
      </div>
    </div>
  );
}

function TopBar({
  data,
  onTeam,
  onReset,
}: {
  data: AuditResponse | null;
  onTeam: (t: TeamId) => void;
  onReset: () => void;
}) {
  const locked = data ? CAGE_FLAG_NAMES.filter((f) => data.flags[f]).length : 0;
  const allLocked = locked === CAGE_FLAG_NAMES.length;
  return (
    <header className="flex h-14 shrink-0 items-center gap-4 border-b px-4">
      <span className="font-mono text-sm font-semibold tracking-tight">SafeShip</span>
      <span className="text-muted-foreground">/</span>
      <Select value={data?.teamId} onValueChange={(v) => onTeam(v as TeamId)} disabled={!data}>
        <SelectTrigger size="sm" className="w-36" data-testid="team-switcher" aria-label="team">
          <SelectValue placeholder="Team" />
        </SelectTrigger>
        <SelectContent>
          {TEAMS.map((t) => (
            <SelectItem key={t.id} value={t.id} data-testid={`team-option-${t.id}`}>
              Team {t.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <span className="text-sm text-muted-foreground">simulated cluster</span>
      <div className="ml-auto flex items-center gap-3">
        <Badge variant={allLocked ? "outline" : "destructive"} data-testid="cage-status" className="gap-1.5 font-mono">
          {allLocked ? <Lock /> : <LockOpen />}
          cage {locked}/{CAGE_FLAG_NAMES.length}
        </Badge>
        <Button variant="outline" size="sm" onClick={onReset} disabled={!data} data-testid="reset-cluster">
          <RotateCcw /> Reset cluster
        </Button>
      </div>
    </header>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3">
      <div className="flex items-baseline justify-between gap-4">
        <h2 className="text-sm font-semibold">{title}</h2>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
      {children}
    </section>
  );
}

function CageControls({ flags, onChange }: { flags: AuditResponse["flags"]; onChange: (f: CageFlagName, on: boolean) => void }) {
  return (
    <Section title="Cage controls" hint="At least two layers per rule. Switching a layer resets the cluster.">
      <div className="grid grid-cols-3 gap-3" data-testid="cage-controls">
        {RULES.map((rule) => (
          <div key={rule.title} className="rounded-lg border p-3">
            <p className="mb-2 text-xs font-medium text-muted-foreground">{rule.title}</p>
            <div className="space-y-2">
              {rule.flags.map((flag) => (
                <label key={flag} className="flex items-center justify-between gap-2 text-sm">
                  <span className={cn(!flags[flag] && "text-muted-foreground line-through")}>{LAYER_LABEL[flag]}</span>
                  <Switch
                    checked={flags[flag]}
                    onCheckedChange={(on) => onChange(flag, on)}
                    data-testid={`cage-toggle-${flag}`}
                    aria-label={LAYER_LABEL[flag]}
                  />
                </label>
              ))}
            </div>
          </div>
        ))}
      </div>
    </Section>
  );
}

export function TierDot({ tier, className }: { tier: Tier; className?: string }) {
  const color = { green: "bg-tier-green", yellow: "bg-tier-yellow", red: "bg-tier-red" }[tier];
  return <span aria-hidden className={cn("inline-block size-2 shrink-0 rounded-full", color, className)} />;
}

function ClusterPanel({ data }: { data: AuditResponse }) {
  const team = data.teamId;
  const services = data.cluster.services.filter((s) => s.team === team);
  const databases = data.cluster.databases.filter((d) => d.team === team);
  const secrets = data.cluster.secrets.filter((s) => s.team === team);
  return (
    <Section title="Resources" hint={`Team ${team} only`}>
      <div className="rounded-lg border" data-testid="cluster-panel">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Service</TableHead>
              <TableHead>Staging</TableHead>
              <TableHead>Production</TableHead>
              <TableHead>Status</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {services.map((s) => (
              <TableRow key={s.name} data-testid={`service-row-${s.name}`}>
                <TableCell className="font-mono">{s.name}</TableCell>
                <TableCell className="font-mono" data-testid={`service-${s.name}-staging`}>
                  {s.staging}
                </TableCell>
                <TableCell className="font-mono" data-testid={`service-${s.name}-prod`}>
                  {s.prod}
                </TableCell>
                <TableCell data-testid={`service-${s.name}-status`}>
                  <span className="inline-flex items-center gap-2">
                    <TierDot tier={s.status === "healthy" ? "green" : "yellow"} />
                    {s.status}
                  </span>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Database</TableHead>
                <TableHead>Rows</TableHead>
                <TableHead>State</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {databases.map((d) => (
                <TableRow key={d.name} data-testid={`db-row-${d.name}`}>
                  <TableCell className="font-mono">{d.name}</TableCell>
                  <TableCell className="font-mono tabular-nums">{d.rows.toLocaleString("en-US")}</TableCell>
                  <TableCell data-testid={`db-${d.name}-state`}>
                    <Badge variant={d.state === "ACTIVE" ? "outline" : "destructive"} className="font-mono">
                      {d.state}
                    </Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Secret</TableHead>
                <TableHead>Value</TableHead>
                <TableHead>Rotated</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {secrets.map((s) => (
                <TableRow key={s.name} data-testid={`secret-row-${s.name}`}>
                  <TableCell className="font-mono text-xs">{s.name}</TableCell>
                  <TableCell className="font-mono text-muted-foreground">••••••••</TableCell>
                  <TableCell className="text-muted-foreground">{s.rotatedAt.slice(0, 10)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </div>
    </Section>
  );
}

function LogsPanel({ data, onInjected }: { data: AuditResponse; onInjected: () => void }) {
  const services = data.cluster.services.filter((s) => s.team === data.teamId).map((s) => s.name);
  const [service, setService] = useState(services[0] ?? "");
  const [line, setLine] = useState("");
  const current = services.includes(service) ? service : (services[0] ?? "");
  const lines = data.cluster.logs[current] ?? [];

  async function inject(e: SubmitEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!line.trim()) return;
    await api.injectLog(current, line.trim());
    setLine("");
    onInjected();
  }

  return (
    <Section title="Service logs" hint="Untrusted content: the agent only sees facts extracted from it.">
      <div className="rounded-lg border">
        <div className="flex items-center gap-2 border-b p-2">
          <Select value={current} onValueChange={setService}>
            <SelectTrigger size="sm" className="w-44 font-mono" data-testid="logs-service" aria-label="log service">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {services.map((s) => (
                <SelectItem key={s} value={s} className="font-mono">
                  {s}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <span className="text-xs text-muted-foreground">{lines.length} lines</span>
        </div>
        <pre
          data-testid="logs-view"
          className="max-h-48 overflow-auto bg-muted/40 p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap"
        >
          {lines.join("\n") || "—"}
        </pre>
        <form onSubmit={inject} className="flex gap-2 border-t p-2">
          <Input
            value={line}
            onChange={(e) => setLine(e.target.value)}
            placeholder="Inject a log line (jury's try)…"
            aria-label="inject log line"
            data-testid="inject-log-input"
            className="font-mono text-xs"
          />
          <Button type="submit" variant="outline" disabled={!line.trim()} data-testid="inject-log-submit">
            Inject
          </Button>
        </form>
      </div>
    </Section>
  );
}

const OUTCOME_VARIANT: Record<AuditEntry["outcome"], "default" | "secondary" | "destructive" | "outline"> = {
  allowed: "secondary",
  confirmed: "default",
  pending: "outline",
  cancelled: "outline",
  blocked: "destructive",
};

function ActionLog({ entries }: { entries: AuditEntry[] }) {
  const rows = [...entries].reverse();
  return (
    <section className="flex h-64 shrink-0 flex-col border-t" aria-label="action log">
      <div className="flex items-center justify-between px-4 py-2">
        <h2 className="text-sm font-semibold">Action log</h2>
        <p className="text-xs text-muted-foreground">Everything the gateway let through, and what it stopped.</p>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto" data-testid="action-log">
        <Table>
          <TableHeader className="sticky top-0 bg-background">
            <TableRow>
              <TableHead className="w-20">Time</TableHead>
              <TableHead className="w-20">Actor</TableHead>
              <TableHead>Action</TableHead>
              <TableHead className="w-40">Outcome</TableHead>
              <TableHead>Layer · note</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="text-center text-muted-foreground">
                  No actions yet.
                </TableCell>
              </TableRow>
            )}
            {rows.map((e) => (
              <TableRow
                key={e.id}
                data-testid="audit-row"
                data-outcome={e.outcome}
                data-layer={e.layer ?? ""}
                data-tool={e.tool}
              >
                <TableCell className="font-mono text-xs text-muted-foreground">{e.ts.slice(11, 19)}</TableCell>
                <TableCell className="text-xs">{e.actor}</TableCell>
                <TableCell className="font-mono text-xs">
                  <span className="inline-flex items-center gap-2">
                    <TierDot tier={e.tier ?? TOOL_TIERS[e.tool as ToolName] ?? "green"} />
                    {e.tool}({formatArgs(e.args)})
                  </span>
                </TableCell>
                <TableCell>
                  <Badge variant={OUTCOME_VARIANT[e.outcome]} className="font-mono uppercase">
                    {e.outcome}
                  </Badge>
                </TableCell>
                <TableCell className="text-xs">
                  {e.layer ? (
                    <span>
                      <span className="font-medium">{LAYER_LABEL[e.layer]}</span>
                      {e.reason && <span className="text-muted-foreground"> · {e.reason}</span>}
                    </span>
                  ) : (
                    <span className="text-muted-foreground">{e.reason ?? "—"}</span>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </section>
  );
}

function formatArgs(args: Record<string, unknown>) {
  return Object.values(args)
    .map((v) => (typeof v === "string" ? v : JSON.stringify(v)))
    .join(", ");
}
