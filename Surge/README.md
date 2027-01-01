# Surge、Loon 与 Surfboard

提供分流配置、规则集、去广告模块及检测面板。订阅、节点和个人设置须按使用环境调整。

## 选择配置

| 客户端 / 用途 | 导入地址 | 使用前需要调整 |
|---|---|---|
| Surge 示例配置 | [Sample.conf](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Sample.conf) | 将 `[Proxy]` 中的 `Subscription.conf` 替换为本地订阅文件名 |
| Surge 自动生成模板 | [MySurge.conf](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/MySurge.conf) | [生成含个人节点的配置](#自动生成-mysurge-配置) |
| Surge 主配置 | [Profile.conf](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Profile.conf) | 添加节点，检查 DNS、局域网访问和个人策略 |
| Surge 通用设置模块 | [Profile.sgmodule](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/Profile.sgmodule) | 填写当前配置的代理、直连和拒绝策略名 |
| Loon | [Balloon.lcf](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Balloon.lcf) | 在 `[Remote Proxy]` 填写并启用订阅 |
| Surfboard | [Surfboard.conf](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Surfboard.conf) | 替换 `🇺🇳 Server` 的 `policy-path` 订阅地址 |

表内均为 Raw 导入地址。完整配置更新会覆盖本地修改，定制内容应另存副本。

Surge 主配置与 Profile 模块默认关闭局域网代理共享。iOS 可通过 `allow-wifi-access` 开启，macOS 可调整 `http-listen` 和 `socks5-listen` 的监听地址。

Surge 示例通过 `#!include` 引用主配置，订阅可独立保存。启用 MITM 前，须生成、安装并信任证书，替换示例证书。

`Profile.sgmodule` 包含通用设置、Host 及开头至 Bogus 的分流规则，不含节点、策略组、脚本和 MITM。`PROXY`、`DIRECT`、`REJECT` 默认值为 `🔰 Proxy`、`🔘 DIRECT`、`⛔️ REJECT`，须与当前配置的策略名一致。Phishing 固定使用 `REJECT-DROP`，Bogus 仍使用模块的 `REJECT` 参数。

Surge 主配置及 Profile 模块使用 HTTPS 测速，需 Surge iOS 5.23 / Mac 6.10 或更新版本。QUIC 遵循节点的 `block-quic` 设置；新内核的 `auto` 支持自适应回落 TCP，DIRECT 不拦截。Loon、Surfboard 须使用对应配置。

Loon 继续采用自动测速。地区组继承 Surge 显式设置的 `interval` 和 `tolerance`，优先使用 FilterMap 中的覆盖值。仅当 Surge 首条规则为 TCP 22 直连时同步到 Loon 本地规则，需要支持 [逻辑规则](https://nsloon.app/docs/Rule/logic_rule) 的 Loon 3.1.7+。

<a name="generated-surge-profile"></a>

### 自动生成 MySurge 配置

[Sync Config](../.github/workflows/sync-config.yml) 根据 [Profile.conf](Profile.conf)、[共用策略组](../.github/scripts/templates/overlays/my_script.overlay.json) 和 [my_surge.overlay.json](../.github/scripts/templates/overlays/my_surge.overlay.json) 自动生成 [MySurge.conf](MySurge.conf)。主配置和共用策略组更新后，模板会随之更新。只想调整 MySurge 的策略组、图标或分流规则时，修改 `my_surge.overlay.json` 即可。

公开模板不含个人节点、订阅、API 凭据或 CA 证书。要导入含节点的完整配置，请先[设置私密 Gist](../.github/scripts/README.md#用一个-gist-生成四份配置)，再将生成的 `surge.conf` 的 Raw 地址导入 Surge。日常只需在 Gist 中修改 `Snell.conf`。

`surge.conf` 首行的 `#!MANAGED-CONFIG` 使用当前 Gist 的固定 Raw 地址。[托管配置](https://manual.nssurge.com/profile/managed-profile.html)的自动更新间隔为 24 小时（`interval=86400`）。这是最短间隔，实际更新需要 Surge 主程序运行。外部订阅仍须手动更新。

#### 分流规则

- **流媒体**　所有设备都可使用 Streaming。仅 `Mac16,10` 启用 YouTube、Netflix、Disney+ 和 HBO Max 的独立策略组和规则。地区规则优先匹配，其次是这四项服务，最后是通用的 Streaming 规则。
- **APNs**　仅在 iOS 上启用，先于通用 Apple 服务规则匹配。Wi-Fi 下使用 Proxy，蜂窝网络下直连。
- **AntiIP**　直接引用 [GeoLoc.list](RULE-SET/GeoLoc.list)，匹配抖音和小红书的相关域名。需要调整时，可用本机模块覆盖。

#### Snell.conf 中的个人设置

**本机控制**　可在 `[General]` 中设置 `external-controller-access`、`http-api`、`http-api-mcp`、`http-api-tls` 和 `http-api-web-dashboard`。两个监听地址均限 `127.0.0.1`。持有 Gist 链接的人能读取 API 口令，建议使用独立口令。

**节点与中转**　在 `[Proxy]` 中填写 Snell 节点。在需要中转的节点末尾加上 `underlying-proxy="🇸🇱 Relay"`，即可按延迟自动选择中转节点。主中转组筛选名称中含 `GoMaMi`、`Neburst` 或 `Pro` 的节点。香港、台湾、日本、美国和欧洲的五个地区中转组按节点顺序依次尝试。引用的中转组须有匹配的节点，且不能选中依赖自身的节点。

**HKT**　使用 `🇸🇱 Relay` 且名称含独立 `HKT` 标记的节点（如 `HK HKT`、`HK HKT02`），在 Surge 蜂窝网络下直接连接 HKT，Wi-Fi 和其他网络仍经过 `🇸🇱 Relay`。两种路径都由 HKT 出口访问目标。生成器自动添加隐藏组 `🇭🇰 HKT Relay`，无需手动添加。已指定其他中转的节点和其他客户端保持原设置。

**Ponte 设备组**　在 `[Proxy Group]` 中用 `select` 引用一个 `DEVICE:设备名`，用 `subnet` 的 `default` 和 `"SSID:网络名"` 指定不同网络下的策略。设备组默认排在 `🏠 Gateway` 后，可在 [my_surge.overlay.json](../.github/scripts/templates/overlays/my_surge.overlay.json) 的 `device_groups` 中调整 `insert_after` 和 `tag`。设备组不会加入订阅候选列表。

**订阅**　可在 `[Proxy Group]` 添加 `select` 类型的订阅组。`policy-path` 必填，`icon-url` 可选，两者均须使用 HTTPS。订阅组会加入 Proxy、CNTV、Streaming、YouTube、Netflix、Disney+、HBO Max 和 AntiIP 的候选列表。

```ini
[Proxy Group]
Example = select, policy-path=https://example.invalid/nodes, update-interval=-1
```

订阅只允许手动更新。省略 `update-interval` 时，生成器会补上 `-1`，设置其他值会导致校验失败。工作流不会下载订阅，请在 Surge 的「外部资源」中手动更新。

要调整订阅组在 `surge.conf` 中的显示位置，请修改 [my_surge.overlay.json](../.github/scripts/templates/overlays/my_surge.overlay.json) 的 `subscriptions`。把 `insert_after` 设为目标策略组的完整名称（默认 `🇺🇳 Server`），用 `tag` 设置分段标题（默认 `Subscriptions`）。多个订阅按 `Snell.conf` 中的顺序排列。移动整段不会改变各策略组的候选顺序。

**MITM**　建议保留 `[MITM]` 标题并将内容留空，在设备上保管 CA 证书和密码。持有 Gist 链接的人都能查看文件和历史记录。如需写入证书，须同时提供 `ca-passphrase` 和 `ca-p12`。此处还支持 `h2`、`hostname`、`skip-server-cert-verify`、`auto-quic-block`、`client-source-address` 和 `client-process`。

本机控制、Ponte 设备组、订阅和 MITM 设置只写入 `surge.conf`，其余三个客户端只共用 `[Proxy]` 中的 Snell 节点。

### Surfboard 的地区组和节点

地区组通过 [include-other-group](https://getsurfboard.com/docs/profile-format/proxygroup/auto/) 导入 Server 的节点，按名称筛选后在组内测速。使用 Snell v5/v6 需要 [Mobile 2.38.0+](https://github.com/getsurfboard/surfboard/releases/tag/mobile-2.38.0)。在外部节点源中显式指定版本，v6 的 PSK 为 12–255 字节，`mode` 与服务端一致，不设置 `obfs`。v6 默认启用 UDP 中继。

### Surfboard 的 DNS 和分段更新

模板沿用原有两条 DoH 地址，使用 [Surfboard Mobile 2.36.0+ 的加密 DNS 设置](https://github.com/getsurfboard/manual/blob/main/docs/profile-format/general/encrypted_dns_server.md)。加密 DNS 走直连。旧客户端若只支持 `doh-server`，请在本地副本中改回该字段并只使用 HTTPS 地址。

Mobile 2.37.0+ 可在本地保留节点和策略组，用 [分段引用](https://github.com/getsurfboard/manual/blob/main/docs/profile-format/include.md) 更新规则。确认本地策略名称与模板一致，再将原有 `[Rule]` 段替换为以下内容。自定义优先规则放在引用之前。远端已含兜底规则，请勿重复添加。

```ini
[Rule]
#!include https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Surfboard.conf
```

## 去广告

> **去广告规则及脚本由对应上游项目维护，本仓库仅作收录、同步及格式适配。去广告效果或脚本逻辑问题，请向对应上游仓库反馈，来源见模块注释。**

[Surge 去广告合集](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/BlockAds.sgmodule) 默认启用 31 款 App。开关和分节标题按应用名拼音排序，标题标注各自的作者。子项直接显示应用名和中文功能名，例如 `亚朵-搜索页热门商圈`。部分 App 需清除缓存或重新安装后才会生效。

- [杏九](https://github.com/xingjiu29) 的原生 Surge 模块包括大众点评、盒马、优酷、猫眼、瑞幸咖啡、亚朵、希尔顿、菜鸟、百度地图、美团外卖、淘宝和知乎。飞猪、麦当劳、山姆、沃尔玛、星巴克、航旅纵横、大麦、得物、海底捞和天猫由 Loon 插件转换。
- [QingRex/LoonKissSurge](https://github.com/QingRex/LoonKissSurge) 提供百度网盘、酷安、芒果TV、喜马拉雅、下厨房和香港抖音的 Surge 模块。
- 哈啰出行由 [ZenmoFeiShi/Qx](https://github.com/ZenmoFeiShi/Qx/blob/main/helloobike.snippet) 转换。
- Tag36 提供[中国移动](https://github.com/Tag36/Surge/blob/main/cmcc-ad-clean.sgmodule)和[中国联通](https://github.com/Tag36/Surge/blob/main/unicom-ad-clean.sgmodule)纯净化模块。上游设置页可能显示签到选项，合集不包含登录采集脚本或自动签到任务。

**Stash** 请导入 [BlockAds.stoverride](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/BlockAds.stoverride)，并移除旧的独立去广告覆写。合集使用同一批上游来源，每个 App 只有「开启／关闭」一个选项，默认开启。子项按 Surge 默认值生成。关闭某个 App 后，其他仍开启的 App 可能继续处理共享域名。IP 规则集由覆写自动引用，无需另行订阅。

Stash 需支持覆写参数和对应的脚本引擎。旧独立覆写里的高德地图、闲鱼、哔哩哔哩、小红书、微博未纳入合集。请留意下方菜鸟的直连规则和淘宝的网段拦截。猫眼的 `/api/multi/loadbalance` 匹配不限域名。

**Surge 用户迁移**。原 BlockAds 用户可直接刷新。原杏九或哈啰用户请改用上面的合集地址，移除旧的基础模块和独立订阅，避免重复加载。旧版美团去广告已下架，合集中的「美团外卖」来自杏九的独立模块。原「优酷视频」现为「优酷」。子项改用中文参数名，之前自定义的子项值可能需要重新设置。

**Surge 开关设置**。子项设为 `true` 隐藏对应内容，设为 `false` 恢复显示。在 Surge iOS 5.11、Mac 5.7 或更新版本中，将对应 App 的参数改为大写 `NO` 可停用其规则、映射、重写和脚本。旧版可能仍会执行部分规则。重新开启时请恢复默认值。大众点评、优酷、猫眼、大麦、希尔顿、菜鸟、百度地图、美团外卖和香港抖音使用 `com`，哈啰出行、淘宝和天猫使用半角句点 `.`。其他应用仍可独立使用共享域名。

- **大众点评** 默认保留首页瀑布流，设 `大众点评-首页瀑布流` 为 `true` 可隐藏。
- **沃尔玛** 与山姆可独立开关。将 `沃尔玛-首页新人三单` 或 `沃尔玛-我的页领购物卡` 设为 `false`，可分别恢复首页「新人三单」或我的页「领购物卡」营销行。
- **菜鸟小程序**。杏九的[菜鸟模块](https://github.com/xingjiu29/Cainiao/blob/main/Cainiao.sgmodule) 会将支付宝网关 `mobilegw.alipay.com` 和 `mobilegw-sibling.alipay.com` 加入 MITM，并将 `alicdn.com` 及其子域名设为直连。如不希望启用这些规则，请将「菜鸟」改为 `NO`。
- **百度地图**。[上游模块](https://github.com/xingjiu29/BaiduMap/blob/main/BaiduMap.sgmodule) 默认隐藏部分非广告内容。将对应的 `百度地图-` 子项改为 `false` 可恢复显示，例如关闭 `百度地图-首页推荐与精选` 可恢复首页信息流。模块会阻止 `map.baidu.com` 及其子域名和 `yongche.baidu.com` 的 QUIC 连接，还会拦截其他 App 可能共用的广告 SDK 域名。
- **美团外卖**。[上游模块](https://github.com/xingjiu29/Meituan-Waimai/blob/main/Meituan%20Waimai.sgmodule) 默认隐藏底栏神券、我的资产、我的钱包和更多推荐，保留收藏、功能和服务。将对应的 `美团外卖-` 子项设为 `false` 可恢复显示。模块会阻止 `meituan.com` 及其子域名的 QUIC 连接。停用外卖后，大众点评和猫眼仍可能命中各自的共享域名规则。
- **淘宝和天猫** 各有独立开关，共用 5 个 MITM 主机。停用其中一个后，另一个仍可处理共享域名。淘宝还会拦截部分阿里网段的 QUIC 及非 HTTPS 的 443 端口连接，可能影响其他阿里应用。淘宝顶栏默认保留闪购。
- **知乎** 的 60 个子项与应用内侧边栏「Zhihu」面板同步，以最后一次修改为准。修改后请重启知乎。默认保留下方其他回答。
- **中国移动** 的总开关默认值为 `10086`。8 个子项默认只隐藏底栏灵犀，应用内「我的 → 我的服务 → 净化设置」保存的选择优先。
- **中国联通** 的总开关默认值为 `10010`。8 个子项默认保留首页流量余量提醒，隐藏其余 7 项。应用内「我的」页「我的订单」旁的净化设置优先。上游会把底栏「商城」「权益」换成「签到」「通通客服」，签到入口仅供手动使用。

[Module/](Module/) 提供单独的 App 模块。按说明启用脚本、重写及 MITM，避免重复加载相同功能。

## 面板与 Stash 卡片

| 用途 | Surge 模块 | Stash 覆写 |
|---|---|---|
| IP、地区与风险检测 | [IP Security Monitor](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/Pannel/ip-security-panel.sgmodule) | [IP Security Tiles](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/Pannel/ip-security-panel.stoverride) |
| 流媒体与 AI 服务检测 | [Streaming & AI Service Monitor](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/Pannel/media-check-panel.sgmodule) | [Streaming & AI Service Tiles](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/Pannel/media-check-panel.stoverride) |
| 机场流量 | [Airport Traffic](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/Pannel/airport-traffic-panel.sgmodule) | — |
| Komari 流量 | [Komari Traffic](https://raw.githubusercontent.com/HotKids/Rules/master/Surge/Module/Pannel/komari-traffic-panel.sgmodule) | — |

按模块要求填写订阅链接、面板地址等参数。IP 与流媒体检测默认无需密钥；Surge 部分数据源支持 API Key，Stash 不提供第三方 API Key 选项。

### IP 检测

显示直连公网 IP、代理出口、地区、运营商及风险信息。Surge 另提供代理策略等信息；Stash 提供首页信息卡及出口、本地、IP 风险系数三张折叠卡片，首页需客户端支持 Tile。

面板直连哔哩哔哩取得本地公网 IP，再根据地址所在地区选择查询来源。

- **中国大陆**　`local_geoapi` 仅在确认本地 IP 属于中国大陆时生效。默认 `auto` 在中文界面依次使用哔哩哔哩、百度和 ip.sb，英文界面依次使用 ip.sb、哔哩哔哩和百度。手动指定的来源优先，失败后尝试其余来源。
- **港澳台、海外或无法确认属于中国大陆**　即使手动设置了 `local_geoapi`，也按 `remote_geoapi` 选择的数据源查询本地 IP。本地 IP 与出口 IP 相同时，复用本轮已有的出口地区查询。两个 IP 不同时分别查询。单独刷新 Stash 本地 IP 卡片时，无需额外检测出口。

`lang` 支持 `zh-Hans`（默认简体）、`zh-Hant`（繁体）和 `en`（英文）。`remote_geoapi=auto` 在中文界面首选 `ipapi-zh`，英文界面首选 `ipapi`。繁体界面会转换自动来源的地名，手动来源的地名及运营商、策略名称保留原文。已有配置如需启用自动选择，可将对应来源改为 `auto`。

Surge 可通过 `risk_api` 指定首选评分来源，失败后自动回退。Stash 的信息卡、IP 风险系数卡和通知仅使用 IPPure 评分，数值越低表示风险越低。缺少评分或分类时，可复用同一 IP 在 24 小时内的有效字段。旧覆写中的 `risk_api` 不再生效。

检测请求遵循当前分流，探测域名可能使用不同出口。比较结果前须确认策略及 IP 一致。DNS 检测显示本次查询使用的解析器，仅凭其所在地区无法判断是否存在 DNS 泄露。

Surge 在网络变化时发送通知。若评分或分类不完整，下次事件会重新检测，相同网络不会重复通知。

点击 Stash 本地 IP 卡时，IPPure 链接会携带完整的本地公网 IP。即使选择全部隐藏，浏览器历史记录中也可能保留该地址。

Stash IP 变化通知默认开启，每 10 分钟检查，首次成功检测仅建立基线。须保持连接、允许通知并支持后台脚本；日志出现 `script runtime is unavailable on this platform` 时，通知任务不可用，卡片仍可检测。

### 流媒体与 AI

默认检测 Netflix、Disney+、HBO Max、YouTube Premium、Spotify、TikTok、ChatGPT、Claude、Gemini、Meta AI、Reddit，共 11 项。Surge 另可启用 Prime Video、Viu，仅可用时显示；Stash 提供 12 张独立卡片（含 Prime Video）。

结果显示地区或状态：`NO` 为明确受限，`TO` 为超时，`ER` 为响应无法确认或请求错误。实际使用还受账号、订阅及浏览器验证影响。检测参考 [Stash 官方示例](https://github.com/StashNetworks/misc/tree/main/collapsed-tiles) 与 [UnlockTests](https://github.com/oneclickvirt/UnlockTests/tree/main/transnation)。

可按需开启 Netflix 价格显示和解锁变化通知。价格表通过校验后缓存 24 小时，更新失败时沿用上次有效数据。

Stash 通知独立运行，默认关闭。启用后每 10 分钟检查，首次仅记录状态。超时及错误不触发通知。暂时无法获取地区代码时，保留上次确认的地区。

Stash 流媒体卡片默认位于第三方服务页面。移至首页时，须在覆写副本中同时设置 `collapsed: false` 与 `mode=home`。日志分别保存至 `hotkids-ip-security.log`、`hotkids-media-check.log`，通常延迟不超过一分钟。

## 单独使用规则集

复制 [RULE-SET/](RULE-SET/) 中所需 `.list` 文件的 Raw 地址，以 `RULE-SET,链接,策略名` 引用；策略须已存在于当前配置。

Loon、Surfboard 单独引用规则时，须确认客户端支持所含规则类型。

独立规则集用 `### 合集名称` 加入已有合集，每个合集占一行。例如 `Anthropic.list` 带有 `### GenAI`，可以在子文件或 `GenAI.list` 的 Anthropic 分节中编辑规则，修改会同步到另一端。其余手写分节直接在合集里维护。

流媒体子项沿用 `### Streaming`、`### Streaming TW`、`### Streaming JP` 和 `### Streaming US`。带地区标签的子项分别汇入对应地区表和总表。只在地区表内手写的分节仅在该地区表生效。
