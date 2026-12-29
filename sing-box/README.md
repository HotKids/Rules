# sing-box

提供完整配置模板，以及 JSON、二进制两种格式的规则集。

## 使用完整配置

使用支持 [Snell 出站](https://sing-box.sagernet.org/configuration/outbound/snell/) 的 sing-box 1.14+ 客户端（本仓库验证版本为 1.14.11），下载并调整 [config.json](https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/config.json) 后导入。

使用要求：

1. 模板使用 Snell v6 占位节点。请替换 `server`、`server_port` 和 `psk`，按服务端要求填写 `userkey` 和 `mode`。
2. 修改节点 `tag` 时，同步调整 `🇺🇳 Server`、地区组等出站引用。
3. TUN 须具备系统及客户端权限；亦可使用 `127.0.0.1:7890` 的 HTTP / SOCKS 混合代理入口。

个人配置须另存副本；远程更新会覆盖节点及本地修改。

<a name="sync-from-a-secret-gist"></a>

## 从私密 Gist 同步

按[四端配置生成说明](../.github/scripts/README.md#用一个-gist-生成四份配置)设置 Gist 后，在 `Snell.conf` 的 `[Proxy]` 中维护 Snell 节点，将生成的 `sing-box.json` 的 Raw 地址导入客户端。请妥善保管链接，持有 Gist 链接的人可以查看节点密钥。

- **版本**　服务端升级至 Snell v6 后，设置 `version=6`。PSK 长度须为 12–255 字节，`user-key` 和 `mode` 与服务端一致。v4 和普通 v5 节点均生成 v4 出站，不支持 v5 的 QUIC 模式。
- **地区**　沿用 MyStash 的节点名称筛选条件，如 `HK01`、`JP01`、`US01`。Server 包含全部本地节点。没有匹配节点的地区组会被省略，对应规则改用主代理。
- **中转**　四个客户端共用 `Snell.conf` 中的中转组名称。生成器将 `underlying-proxy="🇸🇱 Relay"` 转换为 `detour`，中转组须有符合[筛选条件](../Surge/README.md#snellconf-中的个人设置)的节点。Surge 订阅组和 MITM 设置不会写入 `sing-box.json`。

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
