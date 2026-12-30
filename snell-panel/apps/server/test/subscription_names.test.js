import { expect, test } from "bun:test";
import { SUBSCRIPTION_FORMATS } from "@snell-panel/shared";
import { subscriptionResult } from "../src/lib/subscription";

function node(nodeName, extra = {}) {
  return {
    nodeName, enabled: true, protocol: "snell", version: "5", countryCode: "US",
    ip: "192.0.2.1", port: 10001, psk: "x".repeat(16), ...extra,
  };
}

// Compare only public labels, never the full subscription.
function names(format, body) {
  if (format === "sing-box") return JSON.parse(body).outbounds.map(n => n.tag);
  if (format === "shadowrocket") {
    return body.split("\n").map(line => decodeURIComponent(line.split("#")[1]));
  }
  if (format === "surge" || format === "loon") {
    return body.split("\n").map(line => /^(.+?) = /.exec(line)?.[1]);
  }
  return Bun.YAML.parse(body).proxies.map(n => n.name);
}

for (const format of SUBSCRIPTION_FORMATS) {
  test(format + " preserves original labels and skips occupied suffixes in input order", () => {
    const rows = [
      node("Pool"), node("Pool", { protocol: "ss2022", version: "2022" }),
      node("Pool (2)"), node("Pool"), node("Pool (4)"), node("Pool (2)"),
      node("Pool (2) (2)"), node("Other"),
    ].map((row, i) => Object.freeze({ ...row, port: row.port + i }));
    const expected = [
      "Pool", "Pool (3)", "Pool (2)", "Pool (5)", "Pool (4)", "Pool (2) (3)", "Pool (2) (2)", "Other",
    ];
    for (let run = 0; run < 2; run++) {
      const result = subscriptionResult(rows, { format, showFlag: false });
      expect(result.count).toBe(rows.length);
      expect(result.incompatible).toBe(0);
      expect(names(format, result.body)).toEqual(expected);
    }
  });
}

test("display names include flags and generated fallback labels before collision checks", () => {
  const rows = [
    node("Edge"), node("Edge", { countryCode: "DE" }), node("Edge", { countryCode: "us" }),
    node("", { asn: 64512, isp: "Example", nodeId: "east" }), node("US AS64512 Example east"),
  ];
  const render = showFlag => names("sing-box", subscriptionResult(rows, { format: "sing-box", showFlag }).body);
  expect(render(true)).toEqual([
    "🇺🇸 Edge", "🇩🇪 Edge", "🇺🇸 Edge (2)", "🇺🇸 US AS64512 Example east", "🇺🇸 US AS64512 Example east (2)",
  ]);
  expect(render(false)).toEqual([
    "Edge", "Edge (2)", "Edge (3)", "US AS64512 Example east", "US AS64512 Example east (2)",
  ]);
});

test("duplicate Surge relay labels keep the same underlying proxy; other formats ignore via", () => {
  const rows = [node("Relay"), node("Relay", { protocol: "ss2022", version: "2022" })];
  for (const format of SUBSCRIPTION_FORMATS) {
    const { body } = subscriptionResult(rows, { format, showFlag: false, via: "Relay" });
    const base = format === "surge" ? "Relay - Relay" : "Relay";
    expect(names(format, body)).toEqual([base, base + " (2)"]);
    if (format === "surge") {
      expect(body.split("\n").every(line => /underlying-proxy = Relay(?:,|$)/.test(line))).toBe(true);
    } else {
      expect(/underlying-proxy|dialer-proxy/.test(body)).toBe(false);
    }
  }
});

test("only eligible records reserve names; disabled or incomplete rows are skipped", () => {
  const rows = [
    node("Edge", { enabled: false }), node("Edge (2)", { ip: null }),
    node("Edge", { version: "6", psk: "short" }), node("Edge"),
    node("Edge (2)", { version: "6", psk: "short" }), node("Edge"),
  ];
  for (const format of ["sing-box", "mihomo", "mihomo-provider"]) {
    const result = subscriptionResult(rows, { format, showFlag: false });
    expect(result.incompatible).toBe(2);
    expect(result.count).toBe(2);
    expect(names(format, result.body)).toEqual(["Edge", "Edge (2)"]);
  }
});
