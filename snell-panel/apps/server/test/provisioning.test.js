import { expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { readdirSync, readFileSync } from "node:fs";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { Hono } from "hono";
import { nodes } from "../src/db/schema";
import { getNode } from "../src/lib/node-repo";
import { hashToken, mintToken } from "../src/lib/token";
import register from "../src/routes/register";
import adminNodes from "../src/routes/nodes";

function setupPanel(sqlite) {
  const migrations = new URL("../drizzle/", import.meta.url);
  for (const name of readdirSync(migrations).filter(name => name.endsWith(".sql")).sort()) {
    sqlite.exec(readFileSync(new URL(name, migrations), "utf8"));
  }
  const db = drizzle(sqlite);
  const app = new Hono();
  app.use("*", async (c, next) => { c.set("db", db); await next(); });
  app.route("/nodes", register);
  app.route("/nodes", adminNodes);
  const request = (path, init) => app.request("/nodes/node/" + path, init, { API_TOKEN: "test-master", ACCESS_TOKEN: "test-admin" });
  return { db, request };
}

test("V6 upgrade checks the stored PSK in UTF-8 bytes before issuing a command", async () => {
  const sqlite = new Database(":memory:");
  try {
    const { db, request } = setupPanel(sqlite);
    await db.insert(nodes).values({
      nodeId: "node", nodeName: "test", protocol: "snell", version: "5", status: "active", createdAt: 1,
    });
    const upgrade = () => request("upgrade", { headers: { Authorization: "Bearer test-admin" } });
    for (const psk of [null, "", "a".repeat(11), "a".repeat(256), "测".repeat(86)]) {
      sqlite.run("UPDATE nodes SET psk = ?", [psk]);
      const response = await upgrade();
      expect(response.status).toBe(409);
      expect(await response.json()).toEqual({ error: expect.stringContaining("12–255 UTF-8 bytes") });
      expect(sqlite.query("SELECT count(*) AS n FROM install_tokens").get().n).toBe(0);
      expect(await getNode(db, "node")).toMatchObject({ status: "active", version: "5", psk });
    }
    for (const psk of ["测".repeat(4), "测".repeat(85)]) {
      sqlite.run("UPDATE nodes SET psk = ?", [psk]);
      expect((await upgrade()).status).toBe(200);
    }
  } finally {
    sqlite.close();
  }
});

for (const [initial, purpose, started, protocol, version] of [
  ["active", "upgrade", "upgrading", "snell", "5"],
  ["pending", "install", "installing", "snell", "5"],
  ["pending", "install", "installing", "ss2022", "2022"],
]) {
  test(`${protocol} ${purpose} can retry after expiry and register`, async () => {
    const sqlite = new Database(":memory:");
    try {
      const { db, request } = setupPanel(sqlite);
      const now = Math.floor(Date.now() / 1000);
      await db.insert(nodes).values({
        nodeId: "node", nodeName: "test", protocol, version, status: initial, createdAt: now,
        psk: initial === "active" ? "test-registration-key" : null,
      });
      const expired = await mintToken(db, "node", purpose, now - 100, 1);
      expect((await request("verify-token?token=" + expired.token)).status).toBe(401);
      expect((await getNode(db, "node")).status).toBe(initial);

      const { token } = await mintToken(db, "node", purpose, now);
      const query = "?token=" + token;
      expect((await request("verify-token" + query)).status).toBe(200);
      expect((await getNode(db, "node")).status).toBe(started);
      const post = body => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      expect((await request("install-failed" + query, post({ operation: purpose, error: "fixture service failure" }))).status).toBe(200);
      expect(await getNode(db, "node")).toMatchObject({ status: "failed", failedOperation: purpose });
      // A late (possibly healthy V5) heartbeat can't erase an upgrade failure.
      const heartbeat = await mintToken(db, "node", "heartbeat", now);
      expect((await request("heartbeat?token=" + heartbeat.token, post({ service_active: true }))).status).toBe(200);
      expect((await getNode(db, "node")).failedOperation).toBe(purpose);

      sqlite.run("UPDATE install_tokens SET expires_at = ? WHERE token = ?", [now - 1, await hashToken(token)]);
      expect((await request("verify-token" + query)).status).toBe(401);
      const headers = { headers: { Authorization: "Bearer test-admin" } };
      expect((await request(purpose === "install" ? "upgrade" : "install", headers)).status).toBe(409);
      const response = await request(purpose, headers);
      expect(response.status).toBe(200);
      const retry = await response.json();
      expect(retry.command).toContain(" " + purpose + " ");
      expect(retry.command).toContain("--version " + (purpose === "upgrade" ? "6" : version));
      const retryQuery = "?token=" + retry.token;
      expect((await request("verify-token" + retryQuery)).status).toBe(200);
      const report = {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ protocol, method: protocol === "ss2022" ? "2022-blake3-aes-128-gcm" : undefined, version: purpose === "upgrade" ? "6" : version, port: 12345, psk: "test-registration-key" }),
      };
      expect((await request("register" + retryQuery, report)).status).toBe(200);
      expect(await getNode(db, "node")).toMatchObject({ status: "active", failedOperation: null, version: purpose === "upgrade" ? "6" : version });
      expect((await request("register" + retryQuery, report)).status).toBe(401);
    } finally {
      sqlite.close();
    }
  });
}

test("migrating old failures preserves credentials and distinguishes a health-only failure", () => {
  const sqlite = new Database(":memory:");
  const migrations = new URL("../drizzle/", import.meta.url);
  try {
    for (const file of readdirSync(migrations).filter(name => /^000[0-4].*\.sql$/.test(name)).sort()) {
      sqlite.exec(readFileSync(new URL(file, migrations), "utf8"));
    }
    const add = sqlite.prepare("INSERT INTO nodes (node_id,node_name,version,status,created_at,registered_at,psk,last_error) VALUES (?,?,?,'failed',1,?,?,?)");
    add.run("upgrade", "test", "5", 1, "stored-key", "upgrade failed with exit code 3");
    add.run("health", "test", "5", 1, "stored-key", "service unavailable");
    add.run("draft", "test", "6", null, null, null);
    sqlite.exec(readFileSync(new URL("0005_failed_operation.sql", migrations), "utf8"));
    expect(sqlite.query("SELECT node_id, failed_operation, psk FROM nodes ORDER BY node_id").all()).toEqual([
      { node_id: "draft", failed_operation: "install", psk: null },
      { node_id: "health", failed_operation: null, psk: "stored-key" },
      { node_id: "upgrade", failed_operation: "upgrade", psk: "stored-key" },
    ]);
  } finally {
    sqlite.close();
  }
});
