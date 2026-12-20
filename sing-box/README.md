# sing-box

提供完整配置模板，以及 JSON、二进制两种格式的规则集。

## 使用完整配置

使用支持 [Snell 出站](https://sing-box.sagernet.org/configuration/outbound/snell/) 的 sing-box 1.14+ 客户端（本仓库验证版本为 1.14.10），下载并调整 [config.json](https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/config.json) 后导入。

使用要求：

1. 模板使用 Snell v6 占位节点。请替换 `server`、`server_port` 和 `psk`，按服务端要求填写 `userkey` 和 `mode`。
2. 修改节点 `tag` 时，同步调整 `🇺🇳 Server`、地区组等出站引用。
3. TUN 须具备系统及客户端权限；亦可使用 `127.0.0.1:7890` 的 HTTP / SOCKS 混合代理入口。

个人配置须另存副本；远程更新会覆盖节点及本地修改。

## 从私密 Gist 同步

[Sync Mihomo Gist](../.github/scripts/README.md#生成私人-mihomo--stash--sing-box-配置) 会从同一份 `snell.yaml` 生成 `sing-box.json`、`mihomo.yaml` 和 `stash.yaml`。在 `snell.yaml` 的顶层或内联 Provider 中维护节点，例如

```yaml
proxies:
  - name: HK01
    type: snell
    server: hk.example.invalid
    port: 443
    version: 6
    psk: "REPLACE_WITH_YOUR_PSK"
    udp: true
```

- v6 的 PSK 必须为 12–255 字节。升级服务端后再改节点版本，移除旧的 HTTP/TLS 混淆设置。多用户服务端可加 `userkey`，流量整形 `mode` 默认使用 `default`。
- v4 和普通 v5 节点按 v4 出站处理，支持 HTTP 混淆，不支持 v5 QUIC 模式。只转换本地 Snell 节点，不下载远程 Provider。
- 地区筛选沿用 MyStash 的节点命名规则，例如 `HK01`、`JP01`、`US01`。全部节点可在 Server 中选择。缺少对应地区的分流规则跟随主代理。
- 同步后将 `sing-box.json` 的 Raw 地址导入客户端。文件包含节点密钥，任何拿到私密 Gist 链接的人都可能读取它，请勿分享。

## 单独使用规则集

| 目录 | 引用时的 `format` | 说明 |
|---|---|---|
| [source/](source/) | `source` | JSON 文本，规则集版本为 2 |
| [rule-set/](rule-set/) | `binary` | 同名 `.srs` 二进制文件 |

在 `route.rule_set` 数组中添加 AI 服务规则集：

```json
{
  "tag": "genai",
  "type": "remote",
  "format": "binary",
  "url": "https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/rule-set/GenAI.srs",
  "download_detour": "direct"
}
```

`download_detour` 须引用已有出站 tag；本目录模板使用 `🔘 Direct`。随后以 `rule_set: "genai"` 匹配并指定出站。

使用文本格式时，将 `format` 改为 `source`，URL 改为 [source/GenAI.json](https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/source/GenAI.json)。

须使用本目录对应格式；升级 sing-box 时，应参照官方迁移说明核对配置。
