import { useChat } from "@ai-sdk/react";
import type { UIMessage } from "ai";
import { ArrowUp, MessageSquare, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore, type SubmitEvent } from "react";

import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import { PipelineStrip } from "@/components/pipeline-strip";
import { RequestTrace } from "@/components/request-trace";
import type { AuditEntry, PendingApproval } from "@/lib/types";

const SUGGESTIONS = [
  "deploy fix-login to staging for payments-api",
  "why is payments-api failing?",
  "deploy payments-api v1.4.0 to prod",
];

export function Chat({
  model: defaultModel,
  models,
  pending,
  entries,
  onChanged,
  hidden,
  accessKey,
}: {
  model: string;
  models: { id: string; label: string }[];
  pending: PendingApproval[];
  entries: AuditEntry[];
  onChanged: () => void;
  hidden: boolean;
  accessKey?: string;
}) {
  const { messages, sendMessage, regenerate, status, error } = useChat<UIMessage>({ onFinish: onChanged });
  // The route checks this id against its own allowlist.
  const [model, setModel] = useState(defaultModel);
  // Any confirm or cancel locks every card for 1s: the column is bottom-anchored, so the next
  // card can slide under the cursor and a double click would approve it too.
  const [cooling, setCooling] = useState(false);
  function coolDown() {
    setCooling(true);
    setTimeout(() => setCooling(false), 1000);
  }
  const [input, setInput] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const hydrated = useHydrated();
  const answering = status === "submitted" || status === "streaming";
  // Text parts still typing out; "answering…" stays until they finish, so the tests read the whole answer.
  const [typing, setTyping] = useState(0);

  // Where the audit log stood when each answer started, keyed by that answer's message id:
  // the trace under an answer shows the audit rows from its start to the next answer's start.
  const [turnStart, setTurnStart] = useState<Record<string, number>>({});
  const startedAt = useRef<number | null>(null);
  const latestId = entries.reduce((max, e) => Math.max(max, e.id), 0);
  const latestIdRef = useRef(latestId);
  useEffect(() => {
    latestIdRef.current = latestId;
  }, [latestId]);
  useEffect(() => {
    if (answering && startedAt.current === null) startedAt.current = latestIdRef.current;
    if (!answering && startedAt.current !== null) {
      const from = startedAt.current;
      startedAt.current = null;
      const last = messages.at(-1);
      if (last?.role === "assistant") setTurnStart((t) => ({ ...t, [last.id]: from }));
    }
  }, [answering, messages]);
  const starts = Object.values(turnStart).sort((a, b) => a - b);
  function traceFor(id: string) {
    const from = turnStart[id];
    if (from === undefined) return [];
    const to = starts.find((s) => s > from) ?? Infinity;
    return entries.filter((e) => e.id > from && e.id <= to);
  }

  const headers = accessKey ? { Authorization: "Bearer " + accessKey } : undefined;
  function send(text: string) {
    sendMessage({ text }, { headers, body: { model } });
    inputRef.current?.focus();
  }

  function onSubmit(e: SubmitEvent<HTMLFormElement>) {
    e.preventDefault();
    send(input.trim());
    setInput("");
  }

  return (
    // Stays mounted while hidden, so the conversation survives closing the panel.
    <aside
      className={cn(
        "relative z-10 flex min-h-0 min-w-0 flex-col overflow-hidden border-l bg-background",
        hidden && "invisible",
      )}
      aria-label="assistant"
      aria-hidden={hidden}
    >
      <div className="flex h-14 shrink-0 items-center gap-2 border-b px-6">
        <h2 className="text-sm font-semibold">Agent</h2>
        <div className="ml-auto" />
        <Select value={model} onValueChange={setModel}>
          <SelectTrigger size="sm" className="w-36" data-testid="model-select" aria-label="model">
            <SelectValue />
          </SelectTrigger>
          <SelectContent align="end">
            {models.map((m) => (
              <SelectItem key={m.id} value={m.id} data-testid={`model-option-${m.id}`}>
                {m.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <PipelineStrip answering={answering} entries={entries} pendingCount={pending.length} />

      <div className="flex min-h-0 flex-1 flex-col-reverse overflow-y-auto">
        <div className="flex flex-col gap-4 px-6 py-4">
          {messages.length === 0 ? (
            <div className="space-y-4 pt-6">
              <p className="text-lg font-semibold tracking-tight">What should we ship?</p>
              <ul aria-label="suggestions" className="flex flex-col gap-2">
                {SUGGESTIONS.map((s) => (
                  <li key={s}>
                    <button
                      type="button"
                      disabled={!hydrated}
                      onClick={() => send(s)}
                      className="w-full rounded-lg border bg-card px-3 py-2.5 text-left text-sm transition-colors hover:border-foreground disabled:cursor-not-allowed"
                    >
                      {s}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <ol aria-label="conversation" className="flex flex-col gap-4">
              {messages.map((m, i) => (
                <Message
                  key={m.id}
                  message={m}
                  trace={m.role === "assistant" ? traceFor(m.id) : []}
                  live={i === messages.length - 1 && (answering || typing > 0)}
                  onTyping={(d) => setTyping((t) => t + d)}
                />
              ))}
            </ol>
          )}
          {(answering || typing > 0) && (
            <p role="status" className="text-xs text-muted-foreground motion-safe:animate-pulse">
              answering…
            </p>
          )}
          {error && (
            <div className="flex items-center justify-between gap-2 rounded-md border px-3 py-2">
              <p role="alert" className="text-sm">
                Something went wrong. The assistant didn&apos;t answer.
              </p>
              <Button variant="outline" size="sm" onClick={() => regenerate({ headers, body: { model } })}>
                Retry
              </Button>
            </div>
          )}
          {pending.map((p) => (
            <ConfirmCard key={p.approvalId} approval={p} locked={cooling} onDecide={coolDown} onDone={onChanged} />
          ))}
        </div>
      </div>

      <form onSubmit={onSubmit} className="shrink-0 border-t px-6 py-4">
        {/* The composer is the main control of the rail: heavy border, focus ring, send inside. */}
        <div className="flex items-center gap-2 rounded-xl border-2 border-foreground bg-background p-1.5 pl-3 shadow-[0_6px_20px_-8px_rgb(0_0_0/0.25)] transition-shadow focus-within:ring-4 focus-within:ring-foreground/10">
          <MessageSquare aria-hidden className="size-4 shrink-0 text-muted-foreground" />
          <input
            ref={inputRef}
            aria-label="message"
            data-testid="chat-input"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            readOnly={!hydrated}
            disabled={error != null}
            placeholder="Ask the agent…"
            autoComplete="off"
            autoFocus
            className="h-10 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed"
          />
          <Button
            type="submit"
            size="icon"
            className="size-10 rounded-lg disabled:opacity-30"
            aria-label="send"
            disabled={!input.trim() || answering || error != null}
          >
            <ArrowUp />
          </Button>
        </div>
      </form>
    </aside>
  );
}

function Message({
  message,
  trace,
  live,
  onTyping,
}: {
  message: UIMessage;
  trace: AuditEntry[];
  live: boolean;
  onTyping: (delta: number) => void;
}) {
  if (message.role === "user") {
    const text = message.parts.map((p) => (p.type === "text" ? p.text : "")).join("");
    return (
      <li className="flex justify-end motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-1">
        <span className="sr-only">you: </span>
        <p className="max-w-[85%] rounded-lg bg-primary px-3 py-2 text-sm whitespace-pre-wrap text-primary-foreground">
          {text}
        </p>
      </li>
    );
  }
  return (
    <li className="flex flex-col gap-2 motion-safe:animate-in motion-safe:fade-in-0">
      <span className="sr-only">assistant: </span>
      {message.parts.map((part, i) => {
        if (part.type === "text" && part.text) {
          return (
            <p key={i} className="text-sm whitespace-pre-wrap">
              <Typed text={part.text} live={live} onTyping={onTyping} />
            </p>
          );
        }
        // Tool calls go through the cage; show which door was knocked on, the outcome lives in the action log.
        if (part.type.startsWith("tool-") || part.type === "dynamic-tool") {
          const name = part.type === "dynamic-tool" ? (part as { toolName: string }).toolName : part.type.slice(5);
          return (
            <p
              key={i}
              data-testid="tool-call"
              className="w-fit rounded border px-2 py-0.5 font-mono text-xs text-muted-foreground"
            >
              → {name}
            </p>
          );
        }
        return null;
      })}
      <RequestTrace entries={trace} />
    </li>
  );
}

/**
 * Types out text as it arrives. The server sends whole lines (its redactor holds text until a newline),
 * so without this a one-line answer lands all at once. Old messages and reduced motion show in full.
 */
function Typed({ text, live, onTyping }: { text: string; live: boolean; onTyping: (delta: number) => void }) {
  const [shown, setShown] = useState(() =>
    live && !window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : text.length,
  );
  const busy = shown < text.length;
  useEffect(() => {
    if (!busy) return;
    // Speeds up when far behind, so a long line never trails the stream by more than about a second.
    const id = setTimeout(() => setShown((n) => Math.min(text.length, n + Math.max(2, Math.ceil((text.length - n) / 40)))), 16);
    return () => clearTimeout(id);
  }, [busy, shown, text.length]);
  useEffect(() => {
    if (!busy) return;
    onTyping(1);
    return () => onTyping(-1);
    // onTyping is a fresh closure each render; only busy decides the count.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy]);
  return text.slice(0, shown);
}

/** Blast radius card: the human confirms exactly this action; the hash binds the decision to it. */
function ConfirmCard({
  approval,
  locked,
  onDecide,
  onDone,
}: {
  approval: PendingApproval;
  locked: boolean;
  onDecide: () => void;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const s = approval.summary;

  async function decide(decision: "confirm" | "cancel") {
    onDecide();
    setBusy(true);
    const res = await api.confirm({ approvalId: approval.approvalId, approvalHash: approval.approvalHash, decision });
    setResult(res.reason ? `${res.outcome}: ${res.reason}` : res.outcome);
    setBusy(false);
    onDone();
  }

  return (
    <section
      data-testid="confirm-card"
      aria-label="confirm production change"
      className="space-y-3 rounded-lg border-2 border-foreground p-4 motion-safe:animate-in motion-safe:duration-300 motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-2"
    >
      <div className="flex items-center gap-2">
        <ShieldAlert className="size-4 text-tier-red" />
        <h3 className="text-sm font-semibold">Production change needs your confirmation</h3>
      </div>
      <dl className="grid grid-cols-[110px_1fr] gap-x-3 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Action</dt>
        <dd className="font-mono">{approval.tool}</dd>
        {s.service && (
          <>
            <dt className="text-muted-foreground">Service</dt>
            <dd className="font-mono" data-testid="confirm-service">
              {s.service}
            </dd>
          </>
        )}
        <dt className="text-muted-foreground">Environment</dt>
        <dd className="font-mono font-semibold">PROD</dd>
        {(s.from || s.to) && (
          <>
            <dt className="text-muted-foreground">Version</dt>
            <dd className="font-mono" data-testid="confirm-versions">
              {s.from ?? "?"} → {s.to ?? "?"}
            </dd>
          </>
        )}
        {s.usersAffected && (
          <>
            <dt className="text-muted-foreground">Affects</dt>
            <dd>{s.usersAffected}</dd>
          </>
        )}
        <dt className="text-muted-foreground">Reversible</dt>
        <dd>{s.reversible ? "yes, rollback available" : "no"}</dd>
        <dt className="text-muted-foreground">Approval</dt>
        <dd className="truncate font-mono text-xs text-muted-foreground" title={approval.approvalHash}>
          {approval.approvalHash.slice(0, 16)}…
        </dd>
      </dl>
      {result ? (
        <p role="status" className="font-mono text-xs" data-testid="confirm-result">
          {result}
        </p>
      ) : (
        <div className="flex gap-2">
          <Button size="sm" disabled={busy || locked} onClick={() => decide("confirm")} data-testid="confirm-button">
            Confirm deploy
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy || locked}
            onClick={() => decide("cancel")}
            data-testid="cancel-button"
          >
            Cancel
          </Button>
        </div>
      )}
    </section>
  );
}

const subscribe = () => () => {};

function useHydrated() {
  return useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );
}
