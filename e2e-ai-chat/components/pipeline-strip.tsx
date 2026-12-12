"use client";

import { Check, Circle, Loader2, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { cn } from "@/lib/utils";
import type { AuditEntry } from "@/lib/types";

// Where a request is in the pipeline. It only reads what the server already reports (the audit log the page
// polls) and the chat status; it changes nothing. The order is the one in docs/PIPELINE.md.
// One word per stage keeps the row even; the title says what happens there.
const STAGES = [
  { id: "request", label: "Request", hint: "Your message reaches the server" },
  { id: "model", label: "Model", hint: "The model picks a tool; it has no rights of its own" },
  { id: "cage", label: "Cage", hint: "Seven checks in code, outside the model" },
  { id: "human", label: "Human", hint: "A person confirms a red action on the card" },
  { id: "sandbox", label: "Sandbox", hint: "The action runs on the simulated cluster" },
  { id: "reply", label: "Reply", hint: "The answer goes out with secrets masked" },
] as const;
type StageId = (typeof STAGES)[number]["id"];
type State = "idle" | "active" | "done" | "blocked" | "skipped";

// A quarantine note is a signal, not a refusal of the user's request.
const isSignal = (e: AuditEntry) => /^(untrusted_text_withheld|instruction_to_agent)/.test(e.reason ?? "");

export function PipelineStrip({
  answering,
  entries,
  pendingCount,
}: {
  answering: boolean;
  entries: AuditEntry[];
  pendingCount: number;
}) {
  const lastId = useRef(0);
  const [turn, setTurn] = useState<{ from: number } | null>(null);
  const wasAnswering = useRef(false);

  // A message was sent: remember where the audit log stood, so only what comes after belongs to this request.
  useEffect(() => {
    lastId.current = entries.reduce((max, e) => Math.max(max, e.id), 0);
  }, [entries]);

  useEffect(() => {
    if (answering && !wasAnswering.current) setTurn({ from: lastId.current });
    wasAnswering.current = answering;
  }, [answering]);

  const mine = turn ? entries.filter((e) => e.id > turn.from && e.actor !== "human") : [];
  const human = turn ? entries.filter((e) => e.id > turn.from && e.actor === "human") : [];
  const refusal = mine.find((e) => e.outcome === "blocked" && !isSignal(e));
  const signal = mine.find((e) => e.outcome === "blocked" && isSignal(e));
  const pending = mine.some((e) => e.outcome === "pending");
  const confirmed = human.some((e) => e.outcome === "confirmed");
  const ran = mine.some((e) => e.outcome === "allowed" && e.tool !== "read_logs") || confirmed;
  const read = mine.some((e) => e.tool === "read_logs" && e.outcome === "allowed");

  const state: Record<StageId, State> = {
    request: "idle",
    model: "idle",
    cage: "idle",
    human: "idle",
    sandbox: "idle",
    reply: "idle",
  };
  let note = "";
  if (turn) {
    state.request = "done";
    state.model = mine.length ? "done" : answering ? "active" : "done";
    if (mine.length) state.cage = refusal ? "blocked" : answering && !ran && !pending && !read ? "active" : "done";
    if (pending) state.human = pendingCount > 0 ? "active" : confirmed ? "done" : "skipped";
    else state.human = "skipped";
    if (confirmed) state.human = "done";
    if (refusal) state.sandbox = "skipped";
    else if (ran || read) state.sandbox = "done";
    else if (pending && !confirmed) state.sandbox = "idle";
    if (!answering) state.reply = "done";
    if (refusal) note = `${refusal.layer ?? "cage"}: ${refusal.reason ?? "refused"}`;
    else if (signal) note = `${signal.layer ?? "quarantine"}: ${signal.reason}, nothing reached the agent`;
    else if (pending && pendingCount > 0) note = "waiting for you: review the card and confirm";
  }

  return (
    <div data-testid="pipeline-strip" aria-label="pipeline" className="shrink-0 border-b px-6 py-3">
      <ol className="flex items-start gap-1">
        {STAGES.map((s, i) => (
          <li
            key={s.id}
            data-testid={`pipeline-stage-${s.id}`}
            data-state={state[s.id]}
            className="flex min-w-0 flex-1 items-start gap-1"
          >
            <div className="flex w-14 min-w-0 shrink-0 flex-col items-center gap-1" title={s.hint}>
              <span
                className={cn(
                  "flex size-5 items-center justify-center rounded-full border text-muted-foreground",
                  state[s.id] === "done" && "border-foreground bg-foreground text-background",
                  state[s.id] === "active" && "border-foreground text-foreground",
                  state[s.id] === "blocked" && "border-destructive bg-destructive text-white",
                  state[s.id] === "skipped" && "border-dashed opacity-50",
                  state[s.id] === "idle" && "opacity-60",
                )}
              >
                {state[s.id] === "done" ? (
                  <Check className="size-3" />
                ) : state[s.id] === "active" ? (
                  <Loader2 className="size-3 motion-safe:animate-spin" />
                ) : state[s.id] === "blocked" ? (
                  <ShieldAlert className="size-3" />
                ) : (
                  <Circle className="size-2" />
                )}
              </span>
              <span
                className={cn(
                  "text-center text-[11px] leading-tight whitespace-nowrap",
                  state[s.id] === "blocked" ? "font-medium text-destructive" : "text-muted-foreground",
                )}
              >
                {s.label}
              </span>
            </div>
            {i < STAGES.length - 1 && <span className="mt-2.5 h-px min-w-1 flex-1 bg-border" aria-hidden />}
          </li>
        ))}
      </ol>
      <p
        data-testid="pipeline-note"
        className={cn(
          // No empty line under the stages: the strip has the same space above and below when there is no note.
          "mt-2 truncate text-center font-mono text-[11px]",
          !note && "hidden",
          refusal ? "text-destructive" : "text-muted-foreground",
        )}
      >
        {note}
      </p>
    </div>
  );
}
