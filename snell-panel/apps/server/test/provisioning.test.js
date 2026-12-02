import { expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { readdirSync, readFileSync } from "node:fs";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { Hono } from "hono";
import { nodes } from "../src/db/schema";
import { getNode } from "../src/lib/node-repo";
import { mintToken } from "../src/lib/token";
import register from "../src/routes/register";

for (const [initial, purpose, started] of [
  ["active", "upgrade", "upgrading"],
  ["pending", "install", "installing"],
]) {
  test(`${purpose} preflight accepts the same token through registration`, async () => {
    const sqlite = new Database(":memory:");
    try {
      const migrations = new URL("../drizzle/", import.meta.url);
      for (const name of readdirSync(migrations).filter(name => name.endsWith(".sql")).sort()) {
        sqlite.exec(readFileSync(new URL(name, migrations), "utf8"));
      }
      const db = drizzle(sqlite);
      const now = Math.floor(Date.now() / 1000);
      await db.insert(nodes).values({
        nodeId: "node", nodeName: "test", version: "5", status: initial, createdAt: now,
      });
      const app = new Hono();
      app.use("*", async (c, next) => { c.set("db", db); await next(); });
      app.route("/nodes", register);
      const request = (path, init) => app.request("/nodes/node/" + path, init, { API_TOKEN: "test-master" });
      const expired = await mintToken(db, "node", purpose, now - 100, 1);
      expect((await request("verify-token?token=" + expired.token)).status).toBe(401);
      expect((await getNode(db, "node")).status).toBe(initial);

      const { token } = await mintToken(db, "node", purpose, now);
      const query = "?token=" + token;
      expect((await request("verify-token" + query)).status).toBe(200);
      expect((await getNode(db, "node")).status).toBe(started);
      const report = {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ protocol: "snell", version: "6", port: 12345, psk: "test-registration-key" }),
      };
      expect((await request("register" + query, report)).status).toBe(200);
      expect(await getNode(db, "node")).toMatchObject({ status: "active", version: "6" });
      expect((await request("register" + query, report)).status).toBe(401);
    } finally {
      sqlite.close();
    }
  });
}
