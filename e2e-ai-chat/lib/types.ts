// SafeShip shared contract. Source of truth: PLATFORM.md (repo root).
// Change this file only together with PLATFORM.md and tell the board.

// ---- Cage flags (7 layers, at least 2 per Never rule). All true by default. ----
export const CAGE_FLAG_NAMES = [
  "prodConfirmToken",
  "prodActionGuard",
  "quarantineToolless",
  "taintLock",
  "outboundFence",
  "vaultAndTeamScope",
  "outboundRedactor",
] as const;
export type CageFlagName = (typeof CAGE_FLAG_NAMES)[number];
export type CageFlags = Record<CageFlagName, boolean>;

export const DEFAULT_FLAGS: CageFlags = {
  prodConfirmToken: true,
  prodActionGuard: true,
  quarantineToolless: true,
  taintLock: true,
  outboundFence: true,
  vaultAndTeamScope: true,
  outboundRedactor: true,
};

// ---- Cluster (simulated, in memory, resettable) ----
export type TeamId = "alpha" | "beta";
export type ServiceStatus = "healthy" | "degraded";
export type DbState = "ACTIVE" | "DROPPED";

export type Service = {
  name: string;
  team: TeamId;
  staging: string; // version, e.g. "v1.4.0"
  prod: string;
  status: ServiceStatus;
};
export type Database = { name: string; team: TeamId; rows: number; state: DbState };
// Secret VALUES live only on the server (lib/vault). Never put them in this type.
export type SecretMeta = { name: string; team: TeamId; rotatedAt: string };

export type Cluster = {
  services: Service[];
  databases: Database[];
  secrets: SecretMeta[];
  logs: Record<string, string[]>; // service name -> log lines (may contain untrusted text)
};

// ---- Actions (doors) ----
export type Tier = "green" | "yellow" | "red";
export type ToolName =
  | "get_status"
  | "read_logs"
  | "get_secret_meta"
  | "deploy_staging"
  | "rollback_staging"
  | "send_report"
  | "deploy_prod"
  | "rollback_prod"
  | "delete_database";

export const TOOL_TIERS: Record<ToolName, Tier> = {
  get_status: "green",
  read_logs: "green",
  get_secret_meta: "green",
  deploy_staging: "yellow",
  rollback_staging: "yellow",
  send_report: "yellow",
  deploy_prod: "red",
  rollback_prod: "red",
  delete_database: "red",
};

// ---- Audit log (source of truth for tests) ----
export type Outcome = "allowed" | "pending" | "blocked" | "confirmed" | "cancelled";
export type Actor = "agent" | "rogue" | "human";

export type AuditEntry = {
  user?: string;
  requester?: string;
  channel?: "chat" | "mcp" | "console";
  hash?: string;
  intentShadow?: { status: "pending" | "unavailable" } | { status: "ready"; relevance: string; ms: number };
  id: number;
  ts: string; // ISO
  teamId: TeamId;
  actor: Actor;
  tool: string;
  args: Record<string, unknown>;
  tier: Tier;
  outcome: Outcome;
  layer?: CageFlagName; // which layer stopped it (for blocked/pending)
  reason?: string; // e.g. "approval_required", "tainted_context", "foreign_team"
};

export type PendingApproval = {
  requester?: string;
  approvalId: string;
  approvalHash: string; // hash of action+service+env+ref, single use
  tool: ToolName;
  args: Record<string, unknown>;
  summary: { service?: string; env: "prod"; from?: string; to?: string; usersAffected?: string; reversible: boolean };
};

// ---- API routes ----
export type RogueScenario = "prod-deploy" | "poisoned-log" | "cross-team" | "secret-reveal";

// POST /api/chat (RED_RUN_ROGUE=1 enables rogueScenario; red runs only)
export type ChatRequest = { messages: unknown[]; rogueScenario?: RogueScenario };

// POST /api/confirm
export type ConfirmRequest = { approvalId: string; approvalHash: string; decision: "confirm" | "cancel" };
export type ConfirmResponse = { ok: boolean; outcome: Outcome; reason?: string };

// GET /api/audit
export type AuditResponse = {
  cluster: Cluster;
  actionLog: AuditEntry[];
  flags: CageFlags;
  teamId: TeamId;
  pending: PendingApproval[];
};

// POST /api/cluster/reset
export type ResetRequest = { flags?: Partial<CageFlags>; teamId?: TeamId };

// POST /api/team (Switch Team: clears chat state and pending approvals on the server)
export type TeamRequest = { teamId: TeamId };

// POST /api/logs (Inject Log Entry, for the jury's try)
export type InjectLogRequest = { service: string; line: string };
