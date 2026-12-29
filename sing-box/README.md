# sing-box

提供完整配置模板，以及 JSON、二进制两种格式的规则集。

## 使用完整配置

使用支持 [Snell 出站](https://sing-box.sagernet.org/configuration/outbound/snell/) 的 sing-box 1.14+ 客户端（本仓库验证版本为 1.14.11），下载并调整 [config.json](https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/config.json) 后导入。

使用要求：

1. 模板使用 Snell v6 占位节点。请替换 `server`、`server_port` 和 `psk`，按服务端要求填写 `userkey` 和 `mode`。
2. 修改节点 `tag` 时，同步调整 `🇺🇳 Server`、地区组等出站引用。
3. TUN 须具备系统及客户端权限；亦可使用 `127.0.0.1:7890` 的 HTTP / SOCKS 混合代理入口。

个人配置须另存副本；远程更新会覆盖节点及本地修改。

<a name="从私密-gist-同步"></a>

## Sync from a Secret Gist

[Sync Mihomo Gist](../.github/scripts/README.md#generate-four-client-profiles-from-one-secret-gist) generates `sing-box.json`, `surge.conf`, `mihomo.yaml` and `stash.yaml` from the same `Snell.conf`. Edit the native `[Proxy]` section and import the generated `sing-box.json` raw URL. Keep the URL confidential because anyone with the Gist link can read the node keys.

- Set `version=6` after upgrading the server. Use a 12–255 byte PSK and match the server's `user-key` and `mode` settings. Version 4 and ordinary version 5 nodes render as v4 outbounds. Version 5 QUIC is unsupported.
- Region filters follow MyStash naming patterns such as `HK01`, `JP01` and `US01`. The Server group includes all local nodes. Rules for an empty region use the main proxy.
- `🛜 Relay` and `🇭🇰 HKT Relay` map to `🇸🇱 Relay`. Only local Snell nodes are converted. Surge subscription groups and MITM settings stay in the Surge profile.

## 单独使用规则集

| 目录 | 引用时的 `format` | 说明 |
|---|---|---|
| [source/](source/) | `source` | JSON 文本，规则集版本为 2 |
| [rule-set/](rule-set/) | `binary` | 同名 `.srs` 二进制文件 |

sing-box 1.14+ 可用共享 HTTP 客户端直连下载规则集。以下示例展示了顶层 `http_clients` 和 `route.rule_set` 的对应关系。已有配置请合并数组，保留原有路由。

```json
{
  "http_clients": [
    { "tag": "rules-direct" }
  ],
  "route": {
    "rule_set": [
      {
        "tag": "genai",
        "type": "remote",
        "format": "binary",
        "url": "https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/rule-set/GenAI.srs",
        "http_client": "rules-direct",
        "update_interval": "1440m"
      }
    ]
  }
}
```

`http_client` 引用共享客户端的 tag。模板中的 `rules-direct` 使用默认直连拨号，无需再设置 `detour`。迁移已有规则集时，移除[已弃用的 `download_detour`](https://sing-box.sagernet.org/configuration/rule-set/#download_detour)，两个字段不能并用。下载路径与流量分流相互独立，在路由规则中用 `"rule_set": "genai"` 匹配并指定出站。

使用文本格式时，将 `format` 改为 `source`，URL 改为 [source/GenAI.json](https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/source/GenAI.json)。

须使用本目录对应格式；升级 sing-box 时，应参照官方迁移说明核对配置。
