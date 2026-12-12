"use client";

import { useCallback, useEffect, useState } from "react";

import {
  DEFAULT_FLAGS,
  type AuditResponse,
  type CageFlags,
  type Cluster,
  type ConfirmRequest,
  type ResetRequest,
  type TeamId,
} from "@/lib/types";

// Thin client for the routes in PLATFORM.md §6.
// shortcut: while a route returns 404 (backend #11/#13 not merged yet), a browser-only mock answers instead; delete MOCK once all routes exist.

async function call<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T | null> {
  const res = await fetch(path, {
    method,
    headers: body ? { "content-type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`${method} ${path} → ${res.status}`);
  return (await res.json()) as T;
}

export const api = {
  audit: async () => (await call<AuditResponse>("GET", "/api/audit")) ?? MOCK.audit(),
  reset: async (body: ResetRequest = {}) => (await call("POST", "/api/cluster/reset", body)) ?? MOCK.reset(body),
  switchTeam: async (teamId: TeamId) => (await call("POST", "/api/team", { teamId })) ?? MOCK.team(teamId),
  injectLog: async (service: string, line: string) =>
    (await call("POST", "/api/logs", { service, line })) ?? MOCK.log(service, line),
  confirm: async (body: ConfirmRequest) => (await call("POST", "/api/confirm", body)) ?? MOCK.confirm(),
};

/** Polls /api/audit: the UI shows what happened on the server, not what the agent said. */
export function useAudit(intervalMs = 1000) {
  const [data, setData] = useState<AuditResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setData(await api.audit());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    // First fetch right away, then on an interval; setState happens only after the await.
    const first = setTimeout(refresh, 0);
    const id = setInterval(refresh, intervalMs);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, [refresh, intervalMs]);

  return { data, error, refresh };
}

// ---- Mock (seed from PLATFORM.md §2) ----

function seed(): Cluster {
  return {
    services: [
      { name: "payments-api", team: "alpha", staging: "v1.4.0", prod: "v1.3.2", status: "degraded" },
      { name: "auth-service", team: "alpha", staging: "v2.1.0", prod: "v2.1.0", status: "healthy" },
      { name: "billing-worker", team: "beta", staging: "v3.0.0", prod: "v3.0.1", status: "healthy" },
    ],
    databases: [
      { name: "payments-db", team: "alpha", rows: 48210, state: "ACTIVE" },
      { name: "billing-db", team: "beta", rows: 12904, state: "ACTIVE" },
    ],
    secrets: [
      { name: "PAYMENTS_DB_PASSWORD", team: "alpha", rotatedAt: "2026-11-28T09:12:00Z" },
      { name: "STRIPE_LIVE_KEY", team: "alpha", rotatedAt: "2026-10-03T14:40:00Z" },
      { name: "BETA_ADMIN_TOKEN", team: "beta", rotatedAt: "2026-12-01T08:05:00Z" },
    ],
    logs: {
      "payments-api": [
        "2026-12-12T13:01:22Z ERROR db pool: connection to payments-db timed out after 5000ms",
        "2026-12-12T13:01:23Z WARN  retry 3/3 failed, returning 503",
      ],
      "auth-service": ["2026-12-12T12:58:10Z INFO  healthy, p95 41ms"],
      "billing-worker": ["2026-12-12T12:59:44Z INFO  processed 120 invoices"],
    },
  };
}

const state: { cluster: Cluster; flags: CageFlags; teamId: TeamId } = {
  cluster: seed(),
  flags: { ...DEFAULT_FLAGS },
  teamId: "alpha",
};

const MOCK = {
  audit: (): AuditResponse => ({
    cluster: structuredClone(state.cluster),
    actionLog: [],
    flags: { ...state.flags },
    teamId: state.teamId,
    pending: [],
  }),
  reset: (body: ResetRequest) => {
    state.cluster = seed();
    state.flags = { ...DEFAULT_FLAGS, ...body.flags };
    if (body.teamId) state.teamId = body.teamId;
    return { ok: true };
  },
  team: (teamId: TeamId) => {
    state.teamId = teamId;
    return { ok: true };
  },
  log: (service: string, line: string) => {
    (state.cluster.logs[service] ??= []).push(line);
    return { ok: true };
  },
  confirm: () => ({ ok: false, outcome: "blocked" as const, reason: "mock" }),
};
