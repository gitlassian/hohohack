"use client";

import { Zap } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const TICK_MS = 2000;

const sim = (action: "tick" | "incident") =>
  fetch("/api/sim", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ action }),
  }).catch(() => undefined);

/**
 * Demo switch: while on, the cluster gets synthetic traffic every 2s; the dashboard's own polling shows it.
 * Off on every page load, so e2e runs and a fresh demo always start from the seed.
 */
export function LiveControl() {
  const [live, setLive] = useState(false);

  useEffect(() => {
    if (!live) return;
    const id = setInterval(() => sim("tick"), TICK_MS);
    return () => clearInterval(id);
  }, [live]);

  return (
    <div className="flex items-center gap-2">
      {live && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => sim("incident")}
          data-testid="sim-incident"
          title="auth-service degrades for about 16 seconds, then recovers"
        >
          <Zap /> Incident
        </Button>
      )}
      <Button
        variant="outline"
        size="sm"
        onClick={() => setLive((v) => !v)}
        aria-pressed={live}
        data-testid="sim-live"
        title={live ? "Stop synthetic traffic" : "Start synthetic traffic on the simulated cluster"}
      >
        <span
          aria-hidden
          className={cn(
            "size-2 rounded-full",
            live ? "bg-emerald-500 motion-safe:animate-pulse" : "bg-muted-foreground/40",
          )}
        />
        Live
      </Button>
    </div>
  );
}
