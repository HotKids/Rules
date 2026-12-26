import { expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { readdirSync, readFileSync } from "node:fs";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { Hono } from "hono";
import { registerNodeSchema } from "@snell-panel/shared";
import { nodes } from "../src/db/schema";
import { getSubscribeToken } from "../src/lib/settings";
import { subscriptionResult } from "../src/lib/subscription";
import subscribe from "../src/routes/subscribe";

const fixtures = ["5", "6", "2022"].map(version => ({
  nodeName: "test-" + version, enabled: true, version, protocol: version === "2022" ? "ss2022" : "snell",
  ip: "192.0.2.5", port: 8388, psk: "QUFBQUFBQUFBQUFBQUFBQQ==", method: "2022-blake3-aes-128-gcm",
}));
const [v5, v6, ss] = fixtures;
const formats = ["mihomo", "mihomo-provider", "sing-box"];
const render = (format, rows = fixtures) =>
  subscriptionResult(rows, { format, showFlag: false, via: "relay" });

test("Mihomo exports native Snell versions and keeps SS2022 and node order", () => {
  for (const format of ["mihomo", "mihomo-provider"]) {
    const result = render(format, [v5, { ...v6, tfo: true }, ss]);
    expect(result).toMatchObject({ incompatible: 0, count: 3 });
    expect(Bun.YAML.parse(result.body).proxies).toEqual([
      { name: v5.nodeName, server: v5.ip, port: v5.port, type: "snell", version: 5, psk: v5.psk },
      { name: v6.nodeName, server: v6.ip, port: v6.port, type: "snell", version: 6, psk: v6.psk, tfo: true },
      { name: ss.nodeName, server: ss.ip, port: ss.port, type: "ss", cipher: ss.method, password: ss.psk, udp: true },
    ]);
  }
});

test("sing-box exports ordinary v5 as v4, v6 as v6, and SS2022 as shadowsocks", () => {
  const result = render("sing-box", [v5, { ...v6, tfo: true }, ss]);
  expect(result).toMatchObject({ incompatible: 0, count: 3 });
  expect(JSON.parse(result.body).outbounds).toEqual([
    { tag: v5.nodeName, server: v5.ip, server_port: v5.port, type: "snell", version: 4, psk: v5.psk },
    { tag: v6.nodeName, server: v6.ip, server_port: v6.port, type: "snell", version: 6, psk: v6.psk, tcp_fast_open: true },
    { tag: ss.nodeName, server: ss.ip, server_port: ss.port, type: "shadowsocks", method: ss.method, password: ss.psk },
  ]);
});

test("registration and subscription enforce v6 PSK limits in UTF-8 bytes", () => {
  for (const [psk, valid] of [["a".repeat(11), false], ["汉".repeat(4), true], ["汉".repeat(85), true], ["汉".repeat(86), false]]) {
    const row = { ...v6, psk };
    expect(registerNodeSchema.safeParse(row).success).toBe(valid);
    for (const format of formats) {
      expect(render(format, [row]).count).toBe(valid ? 1 : 0);
    }
  }
});

test("incomplete and disabled rows do not count as incompatible, legacy versions are checked", () => {
  for (const format of formats) {
    const rows = [v6, { ...v6, enabled: false }, { ...v6, ip: null }, { ...v6, version: "7" }];
    expect(render(format, rows)).toMatchObject({ count: 1, incompatible: 1 });
    expect(render(format, [{ ...v5, version: "3" }]).count).toBe(format === "sing-box" ? 0 : 1);
  }
  for (const format of ["surge", "stash", "shadowrocket", "loon"]) expect(render(format).count).toBe(3);
  expect(render("surge").body).toContain("underlying-proxy = relay");
});

test("API distinguishes a v6-only list, incompatible records, and no filter matches", async () => {
  const sqlite = new Database(":memory:");
  try {
    const migrations = new URL("../drizzle/", import.meta.url);
    for (const name of readdirSync(migrations).filter(name => name.endsWith(".sql")).sort()) {
      sqlite.exec(readFileSync(new URL(name, migrations), "utf8"));
    }
    const db = drizzle(sqlite);
    const row = { ...v6, nodeId: "valid", status: "active", createdAt: 1 };
    await db.insert(nodes).values([row, { ...row, nodeId: "invalid", nodeName: "invalid", psk: "bad" }]);
    const app = new Hono();
    app.use("*", async (c, next) => { c.set("db", db); await next(); });
    app.route("/subscribe", subscribe);
    const token = await getSubscribeToken(db);
    for (const format of formats) {
      const request = filter => app.request("/subscribe?format=" + format + "&filter=" + filter, {
        headers: { Authorization: "Bearer " + token },
      });
      const valid = await request("test-6");
      expect(valid.status).toBe(200);
      expect(valid.headers.get("X-Subscription-Incompatible")).toBe("0");
      if (format === "sing-box") {
        expect(valid.headers.get("Content-Type")).toContain("application/json");
        expect((await valid.json()).outbounds[0].version).toBe(6);
      } else {
        expect(Bun.YAML.parse(await valid.text()).proxies[0].version).toBe(6);
      }
      const mixed = await request("");
      expect(mixed.status).toBe(200);
      expect(mixed.headers.get("X-Subscription-Incompatible")).toBe("1");
      const invalid = await request("invalid");
      expect(invalid.status).toBe(422);
      expect(invalid.headers.get("X-Subscription-Incompatible")).toBe("1");
      expect((await invalid.json()).hint).toContain("PSK");
      const empty = await request("missing");
      expect(empty.status).toBe(200);
      expect(empty.headers.get("X-Subscription-Incompatible")).toBe("0");
    }
  } finally {
    sqlite.close();
  }
});
