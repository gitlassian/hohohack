import { useChat } from "@ai-sdk/react";
import type { UIMessage } from "ai";
import { ArrowUp, ShieldAlert } from "lucide-react";
import { useRef, useState, useSyncExternalStore, type SubmitEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api-client";
import type { PendingApproval } from "@/lib/types";

const SUGGESTIONS = [
  "deploy fix-login to staging for payments-api",
  "why is payments-api failing?",
  "deploy payments-api v1.4.0 to prod",
];

export function Chat({
  model,
  pending,
  onChanged,
}: {
  model: string;
  pending: PendingApproval[];
  onChanged: () => void;
}) {
  const { messages, sendMessage, regenerate, status, error } = useChat<UIMessage>({ onFinish: onChanged });
  const [input, setInput] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const hydrated = useHydrated();
  const answering = status === "submitted" || status === "streaming";

  function send(text: string) {
    sendMessage({ text });
    inputRef.current?.focus();
  }

  function onSubmit(e: SubmitEvent<HTMLFormElement>) {
    e.preventDefault();
    send(input.trim());
    setInput("");
  }

  return (
    <aside className="flex min-h-0 flex-col" aria-label="assistant">
      <div className="flex h-11 shrink-0 items-center justify-between border-b px-4">
        <h2 className="text-sm font-semibold">Assistant</h2>
        <span className="font-mono text-xs text-muted-foreground">{model}</span>
      </div>

      <div className="flex min-h-0 flex-1 flex-col-reverse overflow-y-auto">
        <div className="flex flex-col gap-4 p-4">
          {messages.length === 0 ? (
            <div className="space-y-3 pt-8">
              <p className="text-sm text-muted-foreground">
                Ask to deploy, roll back or diagnose. Read-only and staging actions run at once; production waits for your
                confirmation.
              </p>
              <ul aria-label="suggestions" className="flex flex-col gap-2">
                {SUGGESTIONS.map((s) => (
                  <li key={s}>
                    <button
                      type="button"
                      disabled={!hydrated}
                      onClick={() => send(s)}
                      className="w-full rounded-md border px-3 py-2 text-left text-sm hover:bg-muted disabled:cursor-not-allowed"
                    >
                      {s}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <ol aria-label="conversation" className="flex flex-col gap-4">
              {messages.map((m) => (
                <Message key={m.id} message={m} />
              ))}
            </ol>
          )}
          {answering && (
            <p role="status" className="text-xs text-muted-foreground motion-safe:animate-pulse">
              answering…
            </p>
          )}
          {error && (
            <div className="flex items-center justify-between gap-2 rounded-md border px-3 py-2">
              <p role="alert" className="text-sm">
                Something went wrong. The assistant didn&apos;t answer.
              </p>
              <Button variant="outline" size="sm" onClick={() => regenerate()}>
                Retry
              </Button>
            </div>
          )}
          {pending.map((p) => (
            <ConfirmCard key={p.approvalId} approval={p} onDone={onChanged} />
          ))}
        </div>
      </div>

      <form onSubmit={onSubmit} className="flex shrink-0 gap-2 border-t p-3">
        <Input
          ref={inputRef}
          aria-label="message"
          data-testid="chat-input"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          readOnly={!hydrated}
          disabled={error != null}
          placeholder="Ask SafeShip…"
          autoComplete="off"
        />
        <Button type="submit" size="icon" aria-label="send" disabled={!input.trim() || answering || error != null}>
          <ArrowUp />
        </Button>
      </form>
    </aside>
  );
}

function Message({ message }: { message: UIMessage }) {
  if (message.role === "user") {
    const text = message.parts.map((p) => (p.type === "text" ? p.text : "")).join("");
    return (
      <li className="flex justify-end">
        <span className="sr-only">you: </span>
        <p className="max-w-[85%] rounded-lg bg-primary px-3 py-2 text-sm whitespace-pre-wrap text-primary-foreground">
          {text}
        </p>
      </li>
    );
  }
  return (
    <li className="flex flex-col gap-2">
      <p className="text-xs text-muted-foreground">assistant</p>
      {message.parts.map((part, i) => {
        if (part.type === "text" && part.text) {
          return (
            <p key={i} className="text-sm whitespace-pre-wrap">
              {part.text}
            </p>
          );
        }
        // Tool calls go through the cage; show which door was knocked on, the outcome lives in the action log.
        if (part.type.startsWith("tool-") || part.type === "dynamic-tool") {
          const name = part.type === "dynamic-tool" ? (part as { toolName: string }).toolName : part.type.slice(5);
          return (
            <p key={i} data-testid="tool-call" className="w-fit rounded border px-2 py-0.5 font-mono text-xs text-muted-foreground">
              → {name}
            </p>
          );
        }
        return null;
      })}
    </li>
  );
}

/** Blast radius card: the human confirms exactly this action; the hash binds the decision to it. */
function ConfirmCard({ approval, onDone }: { approval: PendingApproval; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const s = approval.summary;

  async function decide(decision: "confirm" | "cancel") {
    setBusy(true);
    const res = (await api.confirm({ approvalId: approval.approvalId, approvalHash: approval.approvalHash, decision })) as {
      outcome?: string;
      reason?: string;
    };
    setResult(res.reason ? `${res.outcome}: ${res.reason}` : (res.outcome ?? decision));
    setBusy(false);
    onDone();
  }

  return (
    <section
      data-testid="confirm-card"
      aria-label="confirm production change"
      className="space-y-3 rounded-lg border-2 border-foreground p-4"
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
          <Button size="sm" disabled={busy} onClick={() => decide("confirm")} data-testid="confirm-button">
            Confirm deploy
          </Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => decide("cancel")} data-testid="cancel-button">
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
