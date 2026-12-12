"use client";

import { Check, Copy, Plug } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";

// The public deployment. Streamable HTTP, POST only (app/api/mcp/route.ts).
const MCP_URL = "https://safeship.vokh.dev/api/mcp";

const STEPS = [
  { title: "Claude Code", code: `claude mcp add --transport http safeship ${MCP_URL}` },
  {
    title: "Any MCP client (JSON config)",
    code: JSON.stringify({ mcpServers: { safeship: { type: "http", url: MCP_URL } } }, null, 2),
  },
];

/** How another agent connects to the same cage over MCP. */
export function McpConnect() {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" data-testid="mcp-connect">
          <Plug /> MCP
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg [&>*]:min-w-0">
        <DialogHeader>
          <DialogTitle>Connect an agent over MCP</DialogTitle>
          <DialogDescription>
            Your agent gets the same actions as the chat, through the same cage. Everything it does shows up in the
            action log.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <Snippet title="Server URL" code={MCP_URL} />
          {STEPS.map((s) => (
            <Snippet key={s.title} title={s.title} code={s.code} />
          ))}
        </div>

        <ul className="space-y-1 text-xs text-muted-foreground">
          <li>Production changes still wait for a human to confirm the card here.</li>
          <li>After a log read or 5 staging/prod actions, further calls are refused until a reset.</li>
          <li>Connect only agents without a shell: one that can send its own HTTP requests can go around the cage.</li>
        </ul>
      </DialogContent>
    </Dialog>
  );
}

function Snippet({ title, code }: { title: string; code: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    await navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }
  return (
    <div>
      <p className="mb-1.5 text-sm font-medium">{title}</p>
      <div className="relative rounded-lg border bg-muted/50">
        <pre className="p-3 pr-11 font-mono text-xs leading-relaxed break-all whitespace-pre-wrap">{code}</pre>
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={copy}
          aria-label={`copy ${title}`}
          className="absolute top-1.5 right-1.5"
        >
          {copied ? <Check /> : <Copy />}
        </Button>
      </div>
    </div>
  );
}
