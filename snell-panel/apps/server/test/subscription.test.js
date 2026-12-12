import { expect, test } from "bun:test";
import { subscriptionResult } from "../src/lib/subscription";

const nodes = ["5", "6", "2022"].map(version => ({
  nodeName: "test-" + version, enabled: true, version, protocol: version === "2022" ? "ss2022" : "snell",
  ip: "192.0.2.5", port: 8388, psk: "QUFBQUFBQUFBQUFBQUFBQQ==", method: "2022-blake3-aes-128-gcm",
}));
const render = (format, rows = nodes) => subscriptionResult(rows, { format, showFlag: false });

test("Mihomo skips Snell v6 without downgrading or changing other clients", () => {
  for (const format of ["mihomo", "mihomo-provider"]) {
    const result = render(format);
    expect(result.incompatible).toBe(1);
    expect(Bun.YAML.parse(result.body).proxies.map(n => n.name)).toEqual(["test-5", "test-2022"]);
    expect(render(format, [nodes[1]])).toEqual({ body: "proxies: []", incompatible: 1, count: 0 });
    expect(render(format, [])).toEqual({ body: "proxies: []", incompatible: 0, count: 0 });
  }
  for (const format of ["surge", "stash", "shadowrocket", "loon"]) expect(render(format).count).toBe(3);
});

test("sing-box gets SS2022 only, inactive nodes do not count as incompatible", () => {
  const result = render("sing-box", [...nodes, { ...nodes[0], enabled: false }]);
  expect(result.incompatible).toBe(2);
  expect(JSON.parse(result.body).outbounds.map(n => n.type)).toEqual(["shadowsocks"]);
});
