"use client";

import { useState, useCallback, useEffect, useRef } from "react";
import { ShieldCheck, Pause, Play, LogOut, KeyRound, Inbox } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Chat } from "@/components/chat";
import type { AccessView } from "@/lib/cage";
import type { ToolResult } from "@/lib/cage";

type Props = { model: string; models: { id: string; label: string }[] };
async function access<T>(key: string, body?: Record<string, string>): Promise<T> {
  const res = await fetch("/api/access", {
    method: body ? "POST" : "GET",
    headers: { Authorization: "Bearer " + key, "content-type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  const value = await res.json();
  if (!res.ok) throw new Error(value.error);
  return value;
}
const errorText = (error: unknown) => (error instanceof Error ? error.message : "Connection failed");
const panel = "rounded-xl border bg-card p-5 shadow-sm";
const brand = (
  <span className="flex items-center gap-2 font-semibold">
    <ShieldCheck size={21} />
    SafeShip <span className="font-normal text-muted-foreground">/ ShopFast</span>
  </span>
);

export function ManagedConsole(props: Props) {
  const [session, setSession] = useState<{ key: string; initial: AccessView }>();
  const [error, setError] = useState("");
  if (session)
    return (
      <Workspace
        {...props}
        {...{ initial: session.initial, token: session.key }}
        logout={() => setSession(undefined)}
      />
    );
  return (
    <main className="grid min-h-dvh place-items-center bg-muted/40 p-5">
      <form
        className={panel + " w-full max-w-sm space-y-5"}
        onSubmit={async (e) => {
          e.preventDefault();
          const key = String(new FormData(e.currentTarget).get("key")).trim();
          try {
            const initial = await access<AccessView>(key);
            setError("");
            setSession({ key, initial });
          } catch (err) {
            setError(errorText(err));
          }
        }}
      >
        {brand}
        <div>
          <h1 className="mb-1 text-xl font-semibold">Project access</h1>
          <p className="text-sm text-muted-foreground">
            Enter your profile key from the local demo terminal. Open a separate tab for the project owner.
          </p>
        </div>
        <label className="block text-sm font-medium">
          Profile key
          <Input className="mt-2" required name="key" type="password" autoComplete="off" />
        </label>
        {error && <p role="alert">{error}</p>}
        <Button className="w-full">
          <KeyRound />
          Open workspace
        </Button>
      </form>
    </main>
  );
}

function Workspace({
  token,
  initial,
  logout,
  model,
  models,
}: Props & { token: string; initial: AccessView; logout: () => void }) {
  const [view, setView] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const seq = useRef(0);
  const refresh = useCallback(async () => {
    const request = ++seq.current;
    try {
      const update = await access<AccessView>(token);
      if (request === seq.current) {
        setView(update);
        setError("");
      }
    } catch (e) {
      if (request === seq.current) setError(errorText(e));
    }
  }, [token]);
  useEffect(() => {
    const timer = setInterval(refresh, 1500);
    return () => clearInterval(timer);
  }, [refresh]);
  async function act(action: string, params: Record<string, string> = {}) {
    setBusy(true);
    setNotice("");
    try {
      const result = await access<ToolResult>(token, { action, ...params });
      if (result.status === "ok") setNotice("Filtered findings · " + JSON.stringify(result.data));
      // Pending and active grants are rendered from the live queue, so no stale "waiting" banner survives approval.
      if (result.status === "blocked") setNotice("Blocked · " + result.reason.replaceAll("_", " "));
    } catch (e) {
      setNotice(errorText(e));
    } finally {
      await refresh();
      setBusy(false);
    }
  }
  const { person, requests, paused, integrity, pending, events } = view;
  const owner = person.role === "owner";
  const active = requests.filter((r) => ["pending", "timed", "once"].includes(r.status));
  const waiting = active.filter((r) => r.status === "pending").length + pending.length;
  return (
    <div className="flex h-dvh flex-col">
      <header className="flex flex-wrap items-center gap-4 border-b px-5 py-3">
        {brand}
        <span className="ml-auto text-sm">
          {person.id} · <span className="capitalize">{person.role}</span>
        </span>
        <Button variant="outline" size="sm" onClick={logout}>
          <LogOut />
          Sign out
        </Button>
      </header>
      <div
        className={"grid min-h-0 flex-1 " + (owner ? "" : "max-lg:overflow-y-auto lg:grid-cols-[minmax(0,1fr)_410px]")}
      >
        <main className="bg-muted/40 p-4 lg:overflow-y-auto lg:p-7">
          <div className="mx-auto max-w-4xl space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h1 className="text-2xl font-semibold tracking-tight">
                  {owner ? "Access requests" : "Service access"}
                </h1>
                <p className="text-sm text-muted-foreground">
                  Team Alpha · {paused ? "Agent actions paused" : "Active"} · {waiting} pending
                </p>
              </div>
              {owner && (
                <Button
                  variant={paused ? "default" : "outline"}
                  disabled={busy}
                  onClick={() => act(paused ? "resume" : "pause")}
                >
                  {paused ? <Play /> : <Pause />}
                  {paused ? "Resume agents" : "Pause agents"}
                </Button>
              )}
            </div>
            {error && (
              <p role="alert" className="text-destructive">
                {error}
              </p>
            )}
            {!owner && (
              <section className={panel}>
                <div className="flex justify-between gap-2 text-sm">
                  <strong>Hourly usage</strong>
                  <span>
                    {view.used} / {person.limit}
                  </span>
                </div>
                <progress
                  aria-label="Hourly usage"
                  className="my-2 h-2 w-full accent-foreground"
                  max={person.limit}
                  value={view.used}
                />
                <p className="text-sm text-muted-foreground">
                  Shared across console, chat and MCP. Status checks are free.
                </p>
                <div className="mt-4 flex flex-wrap gap-2">
                  {view.services.map((service) => (
                    <Button
                      variant="outline"
                      key={service}
                      disabled={busy || paused}
                      onClick={() => act("read", { service })}
                    >
                      Read {service} facts
                    </Button>
                  ))}
                </div>
              </section>
            )}
            {notice && (
              <p role="status" className="rounded-lg border bg-background p-3 text-sm wrap-anywhere">
                {notice}
              </p>
            )}
            <section className={panel}>
              <h2 className="mb-2 flex items-center gap-2 font-semibold">
                <Inbox size={18} />
                {owner ? "Review queue" : "My requests"}
              </h2>
              {!active.length && !pending.length && (
                <p className="text-sm text-muted-foreground">No pending requests or active grants.</p>
              )}
              {!owner && requests[0] && !active.includes(requests[0]) && (
                <p className="text-sm" role="status">
                  Last request · {requests[0].service} · {requests[0].status}
                </p>
              )}
              {active.map((r) => (
                <article key={r.id} className="flex flex-wrap items-center justify-between gap-3 border-t py-4">
                  <div>
                    <strong>
                      {r.user} · {r.service}
                    </strong>
                    <p className="text-sm">Filtered log facts · {r.channel}</p>
                    <p className="text-xs text-muted-foreground">
                      {r.status === "pending"
                        ? "Awaiting owner"
                        : r.status === "once"
                          ? "Ready for one read"
                          : "Access granted"}{" "}
                      · {Math.ceil((r.expires - view.now) / 1000)}s left
                      {!owner && r.status !== "pending" && " · Repeat the read to use this grant."}
                    </p>
                  </div>
                  {owner && (
                    <div className="flex flex-wrap gap-2">
                      {(r.status === "pending"
                        ? [
                            ["deny", "Deny"],
                            ["once", "Allow once"],
                            ["timed", "Allow 5 min"],
                          ]
                        : [["revoke", "Revoke"]]
                      ).map(([a, label]) => (
                        <Button
                          key={a}
                          aria-label={label + " for " + r.user + " " + r.service}
                          variant={a === "timed" ? "default" : "outline"}
                          disabled={busy || (paused && ["once", "timed"].includes(a))}
                          onClick={() => act(a, { id: r.id })}
                        >
                          {label}
                        </Button>
                      ))}
                    </div>
                  )}
                </article>
              ))}
              {pending.map((p) => (
                <article key={p.approvalId} className="space-y-2 border-t py-4">
                  <strong>
                    {p.requester} · {p.tool} · {String(p.args.service ?? p.args.db)}
                  </strong>
                  <p className="text-sm">
                    Production · {p.summary.from} → {p.summary.to} · {p.summary.usersAffected} ·{" "}
                    {p.summary.reversible ? "Reversible" : "Irreversible"}
                  </p>
                  <div className="flex gap-2">
                    {["cancel", "confirm"].map((a) => (
                      <Button
                        key={a}
                        variant={a === "confirm" ? "destructive" : "outline"}
                        disabled={busy || (paused && a === "confirm")}
                        onClick={() => act(a, { id: p.approvalId, hash: p.approvalHash })}
                      >
                        {a === "cancel" ? "Cancel" : "Confirm"} {p.tool}
                      </Button>
                    ))}
                  </div>
                </article>
              ))}
            </section>
            <section className={panel}>
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-semibold">Decision history</h2>
                {integrity && (
                  <span className="text-sm" title={integrity.head}>
                    {integrity.valid ? "Chain verified" : "Chain mismatch"} · {integrity.count} events
                  </span>
                )}
              </div>
              {!events.length && <p className="text-sm text-muted-foreground">Actions and reviews will appear here.</p>}
              {events.map((row) => (
                <div key={row.id} className="grid grid-cols-[auto_1fr_auto] items-start gap-3 border-t py-3 text-sm">
                  <span className="font-mono text-xs text-muted-foreground">
                    {new Date(row.ts).toLocaleTimeString()}
                  </span>
                  <div className="wrap-anywhere">
                    <strong>{row.user}</strong> · {row.tool} {String(row.args.service ?? "")}{" "}
                    {String(row.args.user ?? "")}
                    <div className="text-xs text-muted-foreground">
                      {row.channel} {row.reason?.replaceAll("_", " ")}{" "}
                      {row.intentShadow?.status === "ready" && "· E5 " + row.intentShadow.relevance}
                    </div>
                  </div>
                  <span className="capitalize">{row.outcome}</span>
                </div>
              ))}
            </section>
          </div>
        </main>
        {!owner && (
          <div className="grid min-h-0 max-lg:min-h-[480px]">
            <Chat
              entries={[...events].reverse()}
              accessKey={token}
              model={model}
              models={models}
              pending={[]}
              hidden={false}
              onChanged={refresh}
            />
          </div>
        )}
      </div>
    </div>
  );
}
