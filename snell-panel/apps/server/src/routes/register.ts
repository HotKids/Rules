import { Hono, type Context } from "hono";
import { zValidator } from "@hono/zod-validator";
import { and, eq } from "drizzle-orm";
import { HEARTBEAT_INTERVAL_SECONDS, heartbeatSchema, installFailedSchema, registerNodeSchema, type NodeProtocol } from "@snell-panel/shared";
import { nodes, type NodeInsert, type NodeRow } from "../db/schema";
import type { AppEnv } from "../env";
import type { Db } from "../db/client";
import { extractToken, hasApiToken } from "../middleware/auth";
import { consumeToken, expectedPurpose, rotateHeartbeatToken, validateToken, type TokenPurpose } from "../lib/token";
import { getNode, nowSeconds } from "../lib/node-repo";
import { lookupGeo } from "../lib/geoip";
import { toNodeDTO } from "../lib/dto";

const router = new Hono<AppEnv>();

/**
 * Authorize a provisioner callback for a node: the master API_TOKEN always
 * passes; otherwise the request must carry a one-time node token matching the
 * node's current lifecycle `purpose`. `consume: true` atomically burns it
 * (register), otherwise it's only validated (pre-flight / failure / heartbeat
 * callbacks that may fire more than once).
 */
async function authorizeNode(
  c: Context<AppEnv>,
  db: Db,
  nodeId: string,
  purpose: TokenPurpose,
  ts: number,
  opts: { consume?: boolean } = {},
): Promise<boolean> {
  if (hasApiToken(c)) return true;
  const token = extractToken(c);
  if (!token) return false;
  return opts.consume
    ? consumeToken(db, token, nodeId, purpose, ts)
    : (await validateToken(db, token, nodeId, ts, [purpose])).ok;
}

/**
 * The ip/port fields a self-reported callback (heartbeat) is allowed to write.
 * Admin-prefilled ip/port stay authoritative; an undefined report leaves the
 * stored value untouched. Returns only the keys that should change.
 */
function reportedIpPort(row: NodeRow, ip?: string | null, port?: number): Partial<NodeInsert> {
  const patch: Partial<NodeInsert> = {};
  if (!row.ipPrefilled && ip !== undefined) patch.ip = ip;
  if (!row.portPrefilled && port !== undefined) patch.port = port;
  return patch;
}

// GET /api/nodes/:id/verify-token — provisioner pre-flight; does NOT consume the token.
router.get("/:id/verify-token", async (c) => {
  const db = c.get("db");
  const id = c.req.param("id");
  if (hasApiToken(c)) return c.json({ ok: true });

  const token = extractToken(c);
  if (!token) return c.json({ ok: false, error: "missing token" }, 401);

  const row = await getNode(db, id);
  if (!row) return c.json({ ok: false, error: "missing" }, 401);

  const ts = nowSeconds();
  const purpose = expectedPurpose(row);
  const res = await validateToken(db, token, id, ts, [purpose]);
  if (!res.ok) return c.json({ ok: false, error: res.reason }, 401);
  // Registration checks the same token purpose after this transition.
  const started = await db.update(nodes)
    .set({ status: purpose === "upgrade" ? "upgrading" : "installing", installStartedAt: ts, lastError: null })
    .where(and(eq(nodes.nodeId, id), eq(nodes.status, row.status)))
    .returning({ id: nodes.nodeId });
  if (!started.length) return c.json({ ok: false, error: "Node status changed; retry preflight" }, 409);
  return c.json({ ok: true });
});

// POST /api/nodes/:id/register — provisioner callback (one-time token OR API_TOKEN)
router.post("/:id/register", zValidator("json", registerNodeSchema), async (c) => {
  const db = c.get("db");
  const id = c.req.param("id");
  const input = c.req.valid("json");

  const row = await getNode(db, id);
  if (!row) return c.json({ error: "Node not found" }, 404);
  const rowProtocol = (row.protocol ?? "snell") as NodeProtocol;
  const inputProtocol = input.protocol ?? (input.version === "2022" ? "ss2022" : "snell");
  if (inputProtocol !== rowProtocol) {
    return c.json({ error: "Protocol mismatch" }, 400);
  }

  // The token's purpose must match the node's lifecycle: a pending node expects
  // an 'install' token, an active/upgrading node an 'upgrade' token.
  const ts = nowSeconds();
  if (!(await authorizeNode(c, db, id, expectedPurpose(row), ts, { consume: true }))) {
    return c.json({ error: "Unauthorized" }, 401);
  }

  // Pre-filled IP/Port stay authoritative; otherwise take the reported values.
  const ip = row.ipPrefilled && row.ip ? row.ip : input.ip ?? row.ip ?? null;
  const port = row.portPrefilled && row.port ? row.port : input.port;

  const geo = ip
    ? await lookupGeo(ip)
    : { countryCode: null, isp: null, asn: null };

  await db
    .update(nodes)
    .set({
      ip,
      port,
      psk: input.psk,
      protocol: rowProtocol,
      version: input.version,
      method: rowProtocol === "ss2022" ? input.method ?? row.method : null,
      status: "active",
      installFinishedAt: ts,
      lastSeenAt: ts,
      lastError: null,
      countryCode: geo.countryCode,
      isp: geo.isp,
      asn: geo.asn,
      registeredAt: ts,
      failedOperation: null,
    })
    .where(eq(nodes.nodeId, id));

  // Hand the node a long-lived heartbeat credential (rotating any prior one) so
  // its periodic health callback authenticates without carrying the master token.
  const { token: heartbeatToken } = await rotateHeartbeatToken(db, id, ts);

  const updated = await getNode(db, id);
  return c.json({
    node: toNodeDTO(updated!),
    heartbeat_token: heartbeatToken,
    heartbeat_interval: HEARTBEAT_INTERVAL_SECONDS,
  });
});

// POST /api/nodes/:id/install-failed — provisioner failure callback.
router.post("/:id/install-failed", zValidator("json", installFailedSchema), async (c) => {
  const db = c.get("db");
  const id = c.req.param("id");
  const ts = nowSeconds();
  const row = await getNode(db, id);
  if (!row) return c.json({ error: "Node not found" }, 404);
  if (!(await authorizeNode(c, db, id, expectedPurpose(row), ts))) {
    return c.json({ error: "Unauthorized" }, 401);
  }
  const input = c.req.valid("json");
  // Older installers report the operation in their error message only.
  const operation = input.operation ?? (
    input.error.startsWith("upgrade failed") ? "upgrade" :
    input.error.startsWith("install failed") ? "install" : expectedPurpose(row)
  );
  if (operation === "upgrade" && row.protocol !== "snell") return c.json({ error: "Protocol mismatch" }, 400);
  await db.update(nodes)
    .set({ status: "failed", failedOperation: operation, installFinishedAt: ts, lastError: input.error })
    .where(and(eq(nodes.nodeId, id), eq(nodes.status, row.status)));
  return c.json({ ok: true });
});

// POST /api/nodes/:id/heartbeat — node-scoped health callback, authenticated by
// the node's long-lived heartbeat token (minted at register) or the master token.
router.post("/:id/heartbeat", zValidator("json", heartbeatSchema), async (c) => {
  const db = c.get("db");
  const id = c.req.param("id");
  const ts = nowSeconds();
  const row = await getNode(db, id);
  if (!row) return c.json({ error: "Node not found" }, 404);
  if (!(await authorizeNode(c, db, id, "heartbeat", ts))) {
    return c.json({ error: "Unauthorized" }, 401);
  }
  const input = c.req.valid("json");
  // Heartbeats own the active/failed distinction, but must not resurrect a node
  // the admin disabled, nor clobber a transient install/upgrade in flight — in
  // those states we only refresh liveness timestamps, leaving status as-is.
  const ownsStatus = row.status === "active" || (row.status === "failed" && !row.failedOperation);
  const patch: Partial<NodeInsert> = {
    lastSeenAt: ts,
    lastCheckAt: ts,
    ...reportedIpPort(row, input.ip, input.port),
  };
  if (ownsStatus) {
    patch.status = input.service_active ? "active" : "failed";
    patch.lastError = input.error ?? null;
  }
  await db.update(nodes).set(patch).where(and(eq(nodes.nodeId, id), eq(nodes.status, row.status)));
  return c.json({ ok: true });
});

export default router;
