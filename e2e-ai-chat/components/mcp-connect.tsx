"use client";

import { Check, Copy, X } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";

// The public deployment. Streamable HTTP, POST only (app/api/mcp/route.ts).
const MCP_URL = "https://safeship.vokh.dev/api/mcp";

const SNIPPETS = [
  { title: "URL", code: MCP_URL },
  { title: "Claude Code", code: `claude mcp add --transport http safeship ${MCP_URL}` },
  { title: "JSON config", code: JSON.stringify({ mcpServers: { safeship: { type: "http", url: MCP_URL } } }, null, 2) },
];

/** The Model Context Protocol mark (Simple Icons "modelcontextprotocol"). */
function McpIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden {...props}>
      <path d="M15.688 2.343a2.588 2.588 0 0 0-3.61 0l-9.626 9.44a.863.863 0 0 1-1.203 0 .823.823 0 0 1 0-1.18l9.626-9.44a4.313 4.313 0 0 1 6.016 0 4.116 4.116 0 0 1 1.204 3.54 4.3 4.3 0 0 1 3.609 1.18l.05.05a4.115 4.115 0 0 1 0 5.9l-8.706 8.537a.274.274 0 0 0 0 .393l1.788 1.754a.823.823 0 0 1 0 1.18.863.863 0 0 1-1.203 0l-1.788-1.753a1.92 1.92 0 0 1 0-2.754l8.706-8.538a2.47 2.47 0 0 0 0-3.54l-.05-.049a2.588 2.588 0 0 0-3.607-.003l-7.172 7.034-.002.002-.098.097a.863.863 0 0 1-1.204 0 .823.823 0 0 1 0-1.18l7.273-7.133a2.47 2.47 0 0 0-.003-3.537z" />
      <path d="M14.485 4.703a.823.823 0 0 0 0-1.18.863.863 0 0 0-1.204 0l-7.119 6.982a4.115 4.115 0 0 0 0 5.9 4.314 4.314 0 0 0 6.016 0l7.12-6.982a.823.823 0 0 0 0-1.18.863.863 0 0 0-1.204 0l-7.119 6.982a2.588 2.588 0 0 1-3.61 0 2.47 2.47 0 0 1 0-3.54l7.12-6.982z" />
    </svg>
  );
}

/** How another agent connects to the same cage over MCP. */
export function McpConnect() {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" data-testid="mcp-connect">
          <McpIcon /> MCP
        </Button>
      </DialogTrigger>
      <DialogContent showCloseButton={false} className="gap-0 p-0 sm:max-w-lg [&>*]:min-w-0">
        {/* Same header as the cage drawer and the agent panel. */}
        <div className="flex h-14 items-center gap-2 border-b px-4">
          <DialogTitle className="flex items-center gap-2 text-sm font-semibold">
            <McpIcon className="size-4" /> MCP
          </DialogTitle>
          <DialogClose asChild>
            <Button variant="ghost" size="icon-sm" aria-label="close MCP" className="ml-auto">
              <X />
            </Button>
          </DialogClose>
        </div>
        <div className="space-y-4 p-4">
          <DialogDescription>Plug any agent into the same cage.</DialogDescription>
          {SNIPPETS.map((s) => (
            <Snippet key={s.title} title={s.title} code={s.code} />
          ))}
          <p className="text-xs text-muted-foreground">
            Prod still waits for your confirm. Agents with a shell can bypass it.
          </p>
        </div>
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
      <p className="mb-1.5 text-xs font-medium text-muted-foreground">{title}</p>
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
