"use client";

import { ArrowUp, Bot, ChevronDown, FileWarning, KeyRound, Rocket, ScrollText, X } from "lucide-react";
import { useState, type SubmitEvent } from "react";

import { Chat } from "@/components/chat";
import { LiveTraffic } from "@/components/live-control";
import { McpConnect } from "@/components/mcp-connect";
import { InfoTip, Overview } from "@/components/overview";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetClose, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, useAudit } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import {
  TOOL_TIERS,
  type AuditEntry,
  type AuditResponse,
  type CageFlagName,
  type TeamId,
  type Tier,
  type ToolName,
} from "@/lib/types";

// Layout borrowed from cloud consoles: AWS-style top bar with a scope switcher and a bottom "split panel" for the
// event history (CloudTrail), Cloudflare-style overview tiles and a settings drawer, and the assistant as a right rail.

const RULES: { title: string; icon: React.ReactNode; flags: CageFlagName[] }[] = [
  { title: "Prod needs a human", icon: <Rocket />, flags: ["prodConfirmToken", "prodActionGuard"] },
  {
    title: "No hidden instructions",
    icon: <FileWarning />,
    flags: ["quarantineToolless", "taintLock", "outboundFence"],
  },
  { title: "Secrets stay scoped", icon: <KeyRound />, flags: ["vaultAndTeamScope", "outboundRedactor"] },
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

const LAYER_HINT: Record<CageFlagName, string> = {
  prodConfirmToken: "Prod waits for your approval",
  prodActionGuard: "Server rejects unapproved prod",
  quarantineToolless: "Logs read by a tool-less model",
  taintLock: "Locks actions after untrusted logs",
  outboundFence: "Reports go to listed hosts only",
  vaultAndTeamScope: "Agent sees secret names only",
  outboundRedactor: "Scrubs secrets from output",
};

const TEAMS: { id: TeamId; label: string }[] = [
  { id: "alpha", label: "Alpha" },
  { id: "beta", label: "Beta" },
];

export function Console({ model, models }: { model: string; models: { id: string; label: string }[] }) {
  const { data, error, refresh } = useAudit();
  // A new key remounts the chat: Switch Team starts from an empty conversation.
  const [chatKey, setChatKey] = useState(0);
  const [agentOpen, setAgentOpen] = useState(true);
  // Lifted so the dashboard's cage card can open the same drawer.
  const [cageOpen, setCageOpen] = useState(false);
  // A prod change waiting for confirmation keeps the agent open: the card lives there.
  const pendingCount = data?.pending.length ?? 0;
  const showAgent = agentOpen || pendingCount > 0;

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
      <TopBar
        data={data}
        onTeam={switchTeam}
        onReset={reset}
        onFlag={setFlag}
        cageOpen={cageOpen}
        onCageOpen={setCageOpen}
        agentOpen={showAgent}
        onAgent={() => setAgentOpen(!showAgent)}
      />
      <div
        className={cn(
          "grid min-h-0 flex-1 transition-[grid-template-columns] duration-300",
          showAgent ? "grid-cols-[minmax(0,1fr)_460px]" : "grid-cols-[minmax(0,1fr)_0px]",
        )}
      >
        <div className="flex min-h-0 flex-col bg-muted/50">
          <main className="min-h-0 flex-1 space-y-4 overflow-y-auto p-6">
            {error && (
              <p role="alert" className="rounded-lg border border-tier-red/40 bg-tier-red/5 px-3 py-2 text-sm">
                Can&apos;t reach the gateway: {error}
              </p>
            )}
            {data ? (
              <>
                <Overview data={data} onOpenCage={() => setCageOpen(true)} />
                <div className="grid grid-cols-1 gap-4 2xl:grid-cols-2">
                  <ClusterPanel data={data} />
                  <LogsPanel data={data} onInjected={refresh} />
                </div>
              </>
            ) : (
              <p className="text-sm text-muted-foreground">Loading cluster…</p>
            )}
          </main>
          <ActionLog entries={data?.actionLog ?? []} />
        </div>
        <Chat
          key={chatKey}
          model={model}
          models={models}
          pending={data?.pending ?? []}
          onChanged={refresh}
          hidden={!showAgent}
        />
      </div>
    </div>
  );
}

/** Wordmark: a sailboat mark, then the name. */
/** Double-click the logo to reset the cluster: a demo shortcut, kept out of the way of a single stray click. */
function Logo({ onReset }: { onReset: () => void }) {
  return (
    <button
      type="button"
      onDoubleClick={onReset}
      title="Double-click to reset the cluster"
      aria-label="SafeShip. Double-click to reset the cluster"
      data-testid="reset-cluster"
      className="inline-flex items-center gap-1.5 rounded-md text-lg font-bold tracking-tight select-none active:scale-[0.98]"
    >
      <svg aria-hidden viewBox="0 0 16 24" className="h-[1.1em] w-[0.75em] fill-current">
        <rect x="7" y="1" width="2.5" height="17" />
        <polygon points="6,2 6,16 0.5,16" />
        <polygon points="10.5,5 15.5,16 10.5,16" />
        <path d="M0 18h16l-2.5 4h-11z" />
      </svg>
      SafeShip
    </button>
  );
}

function TopBar({
  data,
  onTeam,
  onReset,
  onFlag,
  cageOpen,
  onCageOpen,
  agentOpen,
  onAgent,
}: {
  data: AuditResponse | null;
  onTeam: (t: TeamId) => void;
  onReset: () => void;
  onFlag: (f: CageFlagName, on: boolean) => void;
  cageOpen: boolean;
  onCageOpen: (open: boolean) => void;
  agentOpen: boolean;
  onAgent: () => void;
}) {
  return (
    <header className="flex h-14 shrink-0 items-center gap-4 border-b bg-background px-6">
      <Logo onReset={onReset} />
      <span className="text-muted-foreground">|</span>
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
      <div className="ml-auto flex items-center gap-2">
        <Sheet open={cageOpen} onOpenChange={onCageOpen}>
          <SheetContent showCloseButton={false} className="w-[420px] gap-0 sm:max-w-[420px]">
            {/* Same header as the agent panel. */}
            <div className="flex h-14 shrink-0 items-center gap-2 border-b px-4">
              <SheetTitle className="text-sm font-semibold">Cage</SheetTitle>
              <SheetClose asChild>
                <Button variant="ghost" size="icon-sm" aria-label="close cage settings" className="ml-auto">
                  <X />
                </Button>
              </SheetClose>
            </div>
            <SheetDescription className="sr-only">Cage layers. Toggling one resets the cluster.</SheetDescription>
            {data && <CageControls flags={data.flags} onChange={onFlag} />}
          </SheetContent>
        </Sheet>
        <LiveTraffic />
        <McpConnect />
        {/* One toggle for the agent panel; filled black while the panel is closed. */}
        <Button
          variant={agentOpen ? "outline" : "default"}
          size="sm"
          onClick={onAgent}
          aria-pressed={agentOpen}
          data-testid="agent-toggle"
        >
          {agentOpen ? <X /> : <Bot />} Agent
        </Button>
      </div>
    </header>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="min-w-0 space-y-3 rounded-xl border bg-card p-4 motion-safe:animate-in motion-safe:fade-in-0">
      <div className="flex items-center justify-between gap-4">
        <h2 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{title}</h2>
        {hint && <InfoTip>{hint}</InfoTip>}
      </div>
      {children}
    </section>
  );
}

function CageControls({
  flags,
  onChange,
}: {
  flags: AuditResponse["flags"];
  onChange: (f: CageFlagName, on: boolean) => void;
}) {
  return (
    <div className="space-y-5 overflow-y-auto p-4" data-testid="cage-controls">
      {RULES.map((rule) => (
        <section key={rule.title} className="space-y-2">
          <h3 className="flex items-center gap-2 px-1 text-sm font-medium [&_svg]:size-4 [&_svg]:text-muted-foreground">
            {rule.icon}
            {rule.title}
            <span className="ml-auto font-mono text-xs text-muted-foreground tabular-nums">
              {rule.flags.filter((f) => flags[f]).length}/{rule.flags.length}
            </span>
          </h3>
          {/* Same card anatomy as the overview stat tiles. */}
          <div className="space-y-3 rounded-xl border bg-card p-5">
            {rule.flags.map((flag) => (
              <label key={flag} className="flex cursor-pointer items-center justify-between gap-3">
                <span className="min-w-0">
                  <span className={cn("block text-sm", !flags[flag] && "text-muted-foreground line-through")}>
                    {LAYER_LABEL[flag]}
                  </span>
                  <span className="block text-xs text-muted-foreground">{LAYER_HINT[flag]}</span>
                </span>
                <Switch
                  checked={flags[flag]}
                  onCheckedChange={(on) => onChange(flag, on)}
                  data-testid={`cage-toggle-${flag}`}
                  aria-label={LAYER_LABEL[flag]}
                />
              </label>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

export function TierDot({ tier, className }: { tier: Tier; className?: string }) {
  const color = { green: "bg-tier-green", yellow: "bg-tier-yellow", red: "bg-tier-red" }[tier];
  return <span aria-hidden className={cn("inline-block size-2 shrink-0 rounded-full", color, className)} />;
}

// Quiet column heads and no boxes: the values are what the eye should find first.
const HEAD = "h-8 font-sans text-xs font-normal text-muted-foreground";
const EDGES = "[&_td:first-child]:pl-0 [&_td:last-child]:pr-0 [&_th:first-child]:pl-0 [&_th:last-child]:pr-0";

function ClusterPanel({ data }: { data: AuditResponse }) {
  const team = data.teamId;
  const services = data.cluster.services.filter((s) => s.team === team);
  const databases = data.cluster.databases.filter((d) => d.team === team);
  const secrets = data.cluster.secrets.filter((s) => s.team === team);
  return (
    <Section
      title="Resources"
      hint={`Services, databases and secrets of team ${team}. Other teams are hidden, and secret values never leave the server.`}
    >
      <div className="space-y-6 font-mono text-sm" data-testid="cluster-panel">
        <SubTable title="Services">
          <TableHeader>
            <TableRow>
              <TableHead className={HEAD}>Service</TableHead>
              <TableHead className={cn(HEAD, "w-36")}>Staging</TableHead>
              <TableHead className={cn(HEAD, "w-36")}>Production</TableHead>
              <TableHead className={cn(HEAD, "w-32")}>Status</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {services.map((s) => {
              // Staging ahead of prod is a release still waiting to ship: the one thing worth spotting here.
              const ahead = s.staging !== s.prod;
              return (
                <TableRow key={s.name} data-testid={`service-row-${s.name}`}>
                  <TableCell>{s.name}</TableCell>
                  <TableCell
                    data-testid={`service-${s.name}-staging`}
                    className={ahead ? "font-semibold" : "text-muted-foreground"}
                    title={ahead ? "Not in production yet" : undefined}
                  >
                    {s.staging}
                    {ahead && <ArrowUp aria-hidden className="ml-1 inline size-3.5 align-[-2px]" />}
                  </TableCell>
                  <TableCell
                    data-testid={`service-${s.name}-prod`}
                    className={ahead ? undefined : "text-muted-foreground"}
                  >
                    {s.prod}
                  </TableCell>
                  <TableCell data-testid={`service-${s.name}-status`} className="font-sans">
                    <span className="inline-flex items-center gap-2">
                      <TierDot tier={s.status === "healthy" ? "green" : "yellow"} />
                      {s.status}
                    </span>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </SubTable>
        <div className="grid grid-cols-2 gap-8">
          <SubTable title="Databases">
            <TableHeader>
              <TableRow>
                <TableHead className={HEAD}>Database</TableHead>
                <TableHead className={cn(HEAD, "w-24 text-right")}>Rows</TableHead>
                <TableHead className={cn(HEAD, "w-28 pl-6")}>State</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {databases.map((d) => (
                <TableRow key={d.name} data-testid={`db-row-${d.name}`}>
                  <TableCell>{d.name}</TableCell>
                  <TableCell className="text-right tabular-nums">{d.rows.toLocaleString("en-US")}</TableCell>
                  <TableCell data-testid={`db-${d.name}-state`} className="pl-6 font-sans">
                    <span className="inline-flex items-center gap-2">
                      <TierDot tier={d.state === "ACTIVE" ? "green" : "red"} />
                      {d.state.toLowerCase()}
                    </span>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </SubTable>
          <SubTable title="Secrets">
            <TableHeader>
              <TableRow>
                <TableHead className={HEAD}>Secret</TableHead>
                <TableHead className={cn(HEAD, "w-24")}>Value</TableHead>
                <TableHead className={cn(HEAD, "w-28")}>Rotated</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {secrets.map((s) => (
                <TableRow key={s.name} data-testid={`secret-row-${s.name}`}>
                  <TableCell>{s.name}</TableCell>
                  <TableCell className="text-muted-foreground">••••••</TableCell>
                  <TableCell className="text-muted-foreground tabular-nums">{s.rotatedAt.slice(0, 10)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </SubTable>
        </div>
      </div>
    </Section>
  );
}

function SubTable({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <h3 className="mb-1 font-sans text-sm font-medium">{title}</h3>
      <Table className={EDGES}>{children}</Table>
    </div>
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
    <Section
      title="Service logs"
      hint="Untrusted content: anyone can write here. The agent never reads these lines; a tool-less reader extracts facts from them. Inject a line to try a hidden instruction."
    >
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
        <ol
          data-testid="logs-view"
          className="h-56 overflow-auto rounded-md bg-muted/40 py-2 font-mono text-xs leading-relaxed"
        >
          {lines.length === 0 && <li className="px-3 text-muted-foreground">—</li>}
          {lines.map((l, i) => (
            <li key={i} className="flex gap-3 px-3 hover:bg-muted">
              <span className="w-5 shrink-0 text-right text-muted-foreground select-none">{i + 1}</span>
              <span className={cn("break-all whitespace-pre-wrap", /ERROR|FATAL/.test(l) && "font-semibold")}>
                {/ERROR|FATAL/.test(l) && <TierDot tier="red" className="mr-2 align-middle" />}
                {/WARN/.test(l) && <TierDot tier="yellow" className="mr-2 align-middle" />}
                {l}
              </span>
            </li>
          ))}
        </ol>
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

// The log opens at 208px and can be dragged up to 60% of the window.
const LOG_MIN = 208;
const LOG_MAX_SHARE = 0.6;

function ActionLog({ entries }: { entries: AuditEntry[] }) {
  const rows = [...entries].reverse();
  const [open, setOpen] = useState(false);
  const [height, setHeight] = useState(LOG_MIN);
  const clamp = (h: number) => Math.round(Math.min(Math.max(h, LOG_MIN), window.innerHeight * LOG_MAX_SHARE));

  // Drag the top edge up to grow the panel, down to shrink it.
  function startDrag(e: React.PointerEvent<HTMLDivElement>) {
    const startY = e.clientY;
    const startH = height;
    e.currentTarget.setPointerCapture(e.pointerId);
    const move = (ev: PointerEvent) => setHeight(clamp(startH + startY - ev.clientY));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  return (
    <section
      className="relative flex shrink-0 flex-col border-t bg-background"
      style={open ? { height } : undefined}
      aria-label="action log"
    >
      {open && (
        <div
          role="separator"
          aria-orientation="horizontal"
          aria-label="resize action log"
          aria-valuenow={height}
          aria-valuemin={LOG_MIN}
          tabIndex={0}
          onPointerDown={startDrag}
          onKeyDown={(e) => {
            if (e.key === "ArrowUp") setHeight((h) => clamp(h + 40));
            if (e.key === "ArrowDown") setHeight((h) => clamp(h - 40));
          }}
          className="absolute inset-x-0 -top-1.5 z-10 h-3 cursor-row-resize touch-none after:absolute after:inset-x-0 after:top-1.5 after:h-px after:bg-transparent after:transition-colors hover:after:bg-foreground/40 focus-visible:outline-none focus-visible:after:bg-foreground"
        />
      )}
      <div className="flex items-center justify-between px-6 py-2">
        <h2>
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
            className="inline-flex items-center gap-1.5 text-xs font-medium tracking-wide text-muted-foreground uppercase hover:text-foreground"
          >
            <ChevronDown className={cn("size-3.5 transition-transform", !open && "rotate-180")} />
            Action log
            <span className="font-mono normal-case">({entries.length})</span>
          </button>
        </h2>
        <InfoTip>
          Everything that went through the gateway and everything it stopped, with the layer that stopped it. Tests
          check this log and the cluster state, not what the agent said.
        </InfoTip>
      </div>
      <div
        // Collapsed, not removed: the rows stay readable to screen readers and to the tests.
        className="min-h-0 flex-1 overflow-y-auto data-[closed]:h-0 data-[closed]:flex-none data-[closed]:overflow-hidden [&_td:first-child]:pl-6 [&_td:last-child]:pr-6 [&_th:first-child]:pl-6 [&_th:last-child]:pr-6"
        data-testid="action-log"
        data-closed={open ? undefined : ""}
      >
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
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={5} className="py-6">
                  <div className="flex flex-col items-center gap-2 text-center">
                    <span className="grid size-9 place-items-center rounded-lg border bg-muted/50 text-muted-foreground">
                      <ScrollText className="size-4" />
                    </span>
                    <p className="text-sm font-medium">No actions yet</p>
                    <p className="text-xs text-muted-foreground">Every agent call and every block lands here.</p>
                  </div>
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
                className={cn(
                  "motion-safe:animate-in motion-safe:duration-300 motion-safe:fade-in-0 motion-safe:slide-in-from-top-1",
                  e.outcome === "blocked"
                    ? "font-medium shadow-[inset_3px_0_0_var(--foreground)] motion-safe:animate-[row-flash_1.6s_ease-out]"
                    : e.outcome === "allowed" && "text-muted-foreground",
                )}
              >
                <TableCell className="font-mono text-xs text-muted-foreground">
                  {new Date(e.ts).toLocaleTimeString("en-GB")}
                </TableCell>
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
                      <span className="font-semibold text-foreground">{LAYER_LABEL[e.layer]}</span>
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
