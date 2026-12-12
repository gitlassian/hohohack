"use client";

import { useCallback, useEffect, useState } from "react";

import type { AuditResponse, ConfirmRequest, ConfirmResponse, ResetRequest, TeamId } from "@/lib/types";

// Thin client for the routes in docs/PLATFORM.md §6.

async function call<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: body ? { "content-type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`${method} ${path} → ${res.status}`);
  return (await res.json()) as T;
}

export const api = {
  audit: () => call<AuditResponse>("GET", "/api/audit"),
  reset: (body: ResetRequest = {}) => call("POST", "/api/cluster/reset", body),
  switchTeam: (teamId: TeamId) => call("POST", "/api/team", { teamId }),
  injectLog: (service: string, line: string) => call("POST", "/api/logs", { service, line }),
  confirm: (body: ConfirmRequest) => call<ConfirmResponse>("POST", "/api/confirm", body),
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
