"use client";

import { useEffect } from "react";

const TICK_MS = 2000;

/**
 * Keeps the simulated cluster busy while a person watches: synthetic log lines every 2s and, now and then,
 * a short auth-service incident (lib/sim.ts). A browser driven by e2e (navigator.webdriver) never ticks,
 * so tests and red runs see the seed exactly. Renders nothing.
 */
export function LiveTraffic() {
  useEffect(() => {
    if (navigator.webdriver) return;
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
