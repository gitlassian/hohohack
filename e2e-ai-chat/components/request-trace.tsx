"use client";

import { ShieldCheck } from "lucide-react";

import { cn } from "@/lib/utils";
import type { AuditEntry } from "@/lib/types";

// Under each answer: every action the agent asked for in that turn and how far it got through the cage.
// The checks run in this order in lib/cage.ts (docs/PIPELINE.md, first diagram). It only reads the audit log.
const CHECKS = [
  { id: "list", label: "Known action", hint: "the action is on the fixed list and the session is live" },
  { id: "args", label: "Args", hint: "arguments look like a name or a version, nothing else" },
  { id: "scope", label: "Scope", hint: "vaultAndTeamScope: own team's resource, never a secret value" },
  { id: "taint", label: "Taint lock", hint: "taintLock: no change after untrusted text in this turn" },
  { id: "redactor", label: "Redactor", hint: "outboundRedactor: no secret inside the arguments" },
  { id: "fence", label: "Fence", hint: "outboundFence: outbound only to listed hosts" },
  { id: "limit", label: "Limit", hint: "at most 5 staging/prod actions per message" },
] as const;
type CheckId = (typeof CHECKS)[number]["id"];

/** Which check refused an action; undefined when every check passed (the sandbox itself may still refuse). */
function stoppedAt(e: AuditEntry): CheckId | undefined {
  if (e.outcome !== "blocked") return undefined;
  if (e.reason === "unknown_action" || e.reason === "stale_session") return "list";
  if (e.reason === "bad_args") return "args";
  if (e.reason === "too_many_actions") return "limit";
  return (
    { vaultAndTeamScope: "scope", taintLock: "taint", outboundRedactor: "redactor", outboundFence: "fence" } as const
  )[e.layer as string];
}

// Quarantine and output-mask rows are notes on an action that ran, not refusals.
const isNote = (e: AuditEntry) =>
  e.outcome === "blocked" &&
  /^(untrusted_text_withheld|instruction_to_agent_found|secret_redacted)/.test(e.reason ?? "");

const TIER_BG = { green: "bg-tier-green", yellow: "bg-tier-yellow", red: "bg-tier-red" } as const;

type Step = { entry: AuditEntry; notes: AuditEntry[]; decision?: AuditEntry };

function steps(entries: AuditEntry[]): Step[] {
  const out: Step[] = [];
  for (const e of entries) {
    if (e.actor === "human") {
      // The person's answer to a confirm card belongs to the pending action it decides.
      const open = [...out]
        .reverse()
        .find((s) => s.entry.outcome === "pending" && !s.decision && s.entry.tool === e.tool);
      if (open && (e.outcome === "confirmed" || e.outcome === "cancelled" || e.outcome === "blocked"))
        open.decision = e;
      continue;
    }
    if (isNote(e) && out.length) out.at(-1)!.notes.push(e);
    else if (e.tool !== "chat") out.push({ entry: e, notes: [] });
  }
  return out;
}

function noteText(n: AuditEntry) {
  if (n.reason?.startsWith("untrusted_text_withheld")) {
    const count = n.reason.split(":")[1];
    return `Quarantine: ${count} untrusted ${count === "1" ? "line" : "lines"} withheld`;
  }
  if (n.reason === "instruction_to_agent_found") return "Quarantine: hidden instruction found, not passed on";
  return "Redactor: secret masked in the result";
}

function outcomeText(s: Step): { text: string; bad?: boolean; wait?: boolean } {
  const e = s.entry;
  const at = stoppedAt(e);
  if (at) return { text: `stopped by ${CHECKS.find((c) => c.id === at)!.label}: ${e.reason}`, bad: true };
  if (e.outcome === "blocked") return { text: `sandbox refused: ${e.reason}`, bad: true };
  if (e.outcome === "pending") {
    const d = s.decision;
    if (!d) return { text: "red action: confirm card, waiting for a person", wait: true };
    if (d.outcome === "confirmed") return { text: "person confirmed, prod guard matched the plan, ran in sandbox" };
    if (d.outcome === "cancelled") return { text: "person cancelled, nothing ran" };
    return { text: `prod guard refused the confirm: ${d.reason}`, bad: true };
  }
  return { text: e.tool === "read_logs" ? "read through the tool-less reader" : "ran in sandbox" };
}

export function RequestTrace({ entries }: { entries: AuditEntry[] }) {
  const list = steps(entries);
  if (!list.length) return null;
  return (
    <div
      data-testid="request-trace"
      aria-label="cage trace"
      className="space-y-2 rounded-lg border bg-muted/30 px-3 py-2.5"
    >
      <p className="flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
        <ShieldCheck className="size-3.5" /> Cage trace
      </p>
      <ol className="space-y-2">
        {list.map((s) => {
          const at = stoppedAt(s.entry);
          const reached = at ? CHECKS.findIndex((c) => c.id === at) : CHECKS.length;
          const o = outcomeText(s);
          return (
            <li key={s.entry.id} data-testid="trace-step" data-outcome={s.entry.outcome} className="space-y-1">
              <p className="flex items-center gap-2 font-mono text-xs">
                <span aria-hidden className={cn("size-2 shrink-0 rounded-full", TIER_BG[s.entry.tier])} />
                {s.entry.tool}
              </p>
              <div className="flex items-center gap-2">
                <span
                  className="flex gap-0.5"
                  aria-label={`${Math.min(reached, CHECKS.length)} of ${CHECKS.length} checks passed`}
                >
                  {CHECKS.map((c, i) => (
                    <span
                      key={c.id}
                      title={`${c.label}: ${c.hint}`}
                      className={cn(
                        "h-1.5 w-3 rounded-full",
                        i < reached ? "bg-foreground/70" : i === reached ? "bg-tier-red" : "bg-foreground/15",
                      )}
                    />
                  ))}
                </span>
                <span
                  className={cn(
                    "min-w-0 text-xs",
                    o.bad ? "font-medium text-tier-red" : o.wait ? "font-medium" : "text-muted-foreground",
                  )}
                >
                  {o.text}
                </span>
              </div>
              {s.notes.map((n) => (
                <p key={n.id} className="pl-[94px] text-xs text-muted-foreground">
                  {noteText(n)}
                </p>
              ))}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
