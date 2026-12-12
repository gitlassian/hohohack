"use client";

import { useEffect } from "react";

const TICK_MS = 2000;

/**
 * Keeps the simulated cluster busy for the demo: synthetic log lines every 2s and, now and then, a short
 * auth-service incident (lib/sim.ts). Opt-in per tab with /?live=1: the plain URL stays quiet, so an open
 * dashboard never writes into a test run or the jury's try. Also off in a hidden tab and under e2e. Renders nothing.
 */
export function LiveTraffic() {
  useEffect(() => {
    if (navigator.webdriver || new URLSearchParams(location.search).get("live") !== "1") return;
    const id = setInterval(() => {
      if (document.hidden) return;
      fetch("/api/sim", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ action: "tick" }),
      }).catch(() => undefined);
    }, TICK_MS);
    return () => clearInterval(id);
  }, []);
  return null;
}
