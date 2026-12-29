# 维护指南

本目录将配置、规则和模块生成到各客户端目录。生成提交前执行统一验证；上游下载不完整时停止发布，保留 GitHub 上的上一份完整产物。

## 目录约定

工作流沿用既有文件名和显示名称。Python、JavaScript、模板和状态文件使用小写下划线命名。外部客户端的文件名和 URL 按各自协议保留。

| 目录 | 维护内容 |
|---|---|
| [workflows/](../workflows/) | 触发条件、权限、并发和发布顺序 |
| [actions/setup-runtime/](../actions/setup-runtime/action.yml) | Python、Node.js 与可选的 sing-box、Mihomo 内核 |
| [scripts/](./) | 命令入口、来源清单、依赖及版本锁定 |
| [templates/](templates/) | 平台静态模板及 [overlays/](templates/overlays/) 差异文件 |
| [config_sync/](config_sync/) | 解析 Surge 配置并生成各客户端配置 |
| [rule_sync/](rule_sync/) | 规则分节、历史比对、ASN 展开 |
| [module_sync/](module_sync/) | 模块合并、格式转换、QX 和 Loon 脚本适配 |
| [gist_sync/](gist_sync/) | Validate shared nodes and render Surge, Mihomo, Stash and sing-box profiles |
| [state/](state/) | 自动更新的规则、脚本归属记录和 ASN 快照，随对应产物一起提交 |
| [tests/](../tests/) | 按 ci、config、rules、modules、gist 分组的离线测试，样本集中在 fixtures |
| [dependabot.yml](../dependabot.yml) | 每周检查 GitHub Actions 依赖 |

## 维护入口

| 需要调整的内容 | 源文件 |
|---|---|
| 通用策略组、路由及 Surge 设置 | [Surge/Profile.conf](../../Surge/Profile.conf) |
| Mihomo 与 Stash 共用的通用设置（模式、日志、Hosts、DNS 等） | [Clash/General.yaml](../../Clash/General.yaml) |
| 平台输出路径、排除项、URL 映射、重命名 | [sync_config.txt](sync_config.txt) |
| 各平台静态基座 | [templates/](templates/) 的 INI 模板及 [singbox.json](templates/singbox.json) |
| Profile 增强模块的元数据、参数与合并操作符 | [profile_module.ini](templates/profile_module.ini) |
| `My*` 私人差异 | [templates/overlays/](templates/overlays/) 的 overlay JSON |
| 手工规则与 Streaming 成员 | [Surge/RULE-SET/](../../Surge/RULE-SET/) |
| 上游规则、模块及去广告合集的来源与参数 | [sync_rules.txt](sync_rules.txt) |
| 面板及检测实现 | [Pannel/](../../Surge/Module/Pannel/) 与 [Scripts/](../../Surge/Module/Scripts/) |

## 本地命令

环境：Python 3.12+、Node.js 22。CI 通过共享 Action 固定 Python 3.12 / Node.js 22，并缓存 Python 依赖。在仓库根目录运行：

```bash
python3 -m pip install -r .github/scripts/requirements.txt
python3 .github/scripts/validate.py
```

`validate.py` 离线检查 Python/JS 语法、YAML/JSON、Sample/Mihomo 等价性、Tile provider 对应关系，并执行 Python 回归与面板模拟测试。

```bash
# 检查当前提交的产物，不生成文件
python3 .github/scripts/validate.py --artifacts-only

# 先检查原文件，再重新生成并验证，会访问远程 include
python3 .github/scripts/validate.py --regenerate

# 分别执行生成器，会修改工作区
python3 .github/scripts/sync_config.py
python3 .github/scripts/sync_rules.py

# 用固定版本的 sing-box 和 Mihomo 编译规则，完成后清理失去来源的二进制文件
python3 .github/scripts/compile_rules.py
```

本轮核心复核日期为 2026-12-26。校验版本见 [sing-box 1.14.11](https://github.com/SagerNet/sing-box/releases/tag/v1.14.11) 和 [Mihomo 1.19.36](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.36)。安装两套核心后，单元测试会额外检查本机首次 TCP 拨号和最终 Mihomo 规则。

Lint 在原始 checkout 检查产物，再在独立工作树重新生成并验证。SRS/MRS 编译与 sing-box 完整配置检查由工作流调用官方内核执行。JavaScript 测试使用模拟响应。

## 配置生成

[sync_config.py](sync_config.py) 调用各平台生成器，具体分工如下。

| 模块 | 职责 |
|---|---|
| [parser.py](config_sync/parser.py) | 平台清单、基座与 Surge 源解析 |
| [common.py](config_sync/common.py) | 路径、公共分组/规则工具与输出格式 |
| [profile_module.py](config_sync/profile_module.py) | Surge Profile 增强模块，保留模块参数和列表合并方式 |
| [surge.py](config_sync/surge.py) | Generate the public [MySurge.conf](../../Surge/MySurge.conf) template and validate policy references |
| [clash.py](config_sync/clash.py) | Clash/Mihomo YAML、增强 JS 和结构化 overlay |
| [stash.py](config_sync/stash.py) | Stash 转译及保留注释的 overlay |
| [loon.py](config_sync/loon.py)、[qx.py](config_sync/qx.py)、[surfboard.py](config_sync/surfboard.py)、[singbox.py](config_sync/singbox.py) | 各平台输出 |
| [pipeline.py](config_sync/pipeline.py) | 按依赖顺序组织生成 |

产物包括 `Surge/MySurge.conf`、`Surge/Module/Profile.sgmodule`、`Clash/Sample.yaml`、`Mihomo.yaml`、`Clash/Script/` 的 JS/Stash 覆写、`Surge/Balloon.lcf`、`Surge/Surfboard.conf`、`Quantumult/Sample.conf` 和 `sing-box/config.json`。没有实质变化时保留原时间戳，避免空提交。

`Profile.sgmodule` 从 `Surge/Profile.conf` 同步 `[General]`、`[Host]`，以及 `[Rule]` 开头至 `Bogus`（含）的一整段规则，仅排除标准 SSH 端口规则。Bypass、Reroute、Private 和 HTTPDNS 等内容保留源中的启用状态、顺序及附加选项；Ponte、节点、策略组、脚本、MITM 和 `Bogus` 后续规则不生成。[profile_module.ini](templates/profile_module.ini) 单独维护元数据、参数、`[Rule Selection]` 的结束边界和 `[General]` 的 `%APPEND%` / `%INSERT%` 操作符。参数声明为 `PROXY:🔰 Proxy,DIRECT:🔘 DIRECT,REJECT:⛔️ REJECT`；`[Rule Policy]` 将对应策略映射到参数，`Bogus` 同样使用 `REJECT` 参数。域名列表默认追加，DNS、开关和端口等普通设置覆盖。主配置、生成器及模板都已处于 `Sync Config` 的触发范围内；工作流会提交生成后的模块，修改产物本身不会反向修改主配置或模板。

`Pannel/` 内已有同名 `.stoverride` 的面板，其顶层 `category`、`icon` 由 `.sgmodule` 的 `#!category`、`#!icon` 同步。分类及一般图标在 Surge 源文件维护，修改会触发 `Sync Config`；源中删除或留空也会移除 Stash 对应字段。IP 面板的 Stash 图标单独固定为 IPPure。卡片内部的图标、名称、描述及布局仍由 Stash 面板维护。

两份面板从 `#!arguments` 读取 Stash 兼容参数默认值，写入静态脚本 `argument`，并生成 `arguments-version: 1` 参数表；支持表单的客户端通过 `stash_options` 覆盖默认值。IP 面板保留数据源、打码、旗帜和通知设置，移除第三方 API Key 及相关选项；`risk_api=null` 使用 IPPure → ProxyCheck → Scamalytics 回退，另提供需显式开启的本机 API 选项。流媒体面板提供 `nfprice` 与 `notify`，不带入 `geminiapikey`；折叠卡片关闭通知，日志收集任务不接收检测参数。Surge 专用的 `event_delay`、`panel_interval`、`viu` 不搬入 Stash，Tile 刷新周期继续由 `interval` 配置。

### 平台清单

`sync_config.txt` 按平台分块：

| 写法 | 含义 |
|---|---|
| `# Platform` | 平台名称 |
| `>> path` | 源文件或输出文件 |
| `# > Skip` | 排除关键词；Surge 块中为全局排除项 |
| `# > Builtin` | 平台基座与注入内容 |
| `<< path` / `<< https://...` | 引入本地文件或远程内容 |
| `# > Mapping` | URL 映射 |
| `# > Rename` | 策略/Provider 名称映射 |
| `# > Gist` | Raw 地址的反代设置 |

Builtin 中的 `# 说明 // 关键词` 以段落注释为插入锚点；规则块支持多段锚点。具体格式和现有例子在清单顶部说明中保留。远程 include 使用公共下载重试；下载失败、目标段缺失或段内只有空行/注释均中止生成，无效内容不进入缓存。

### 私人 overlay

Use `my<name>.overlay.json` for each variant. Set `output` to its repository-relative path. JavaScript overlays derive from `Clash/Script/Script.js` or the overlay named in `extends`. Use `stash_output` for an additional Stash override. The Surge generator owns `Surge/MySurge.conf`. Edit the overlays instead of generated files.

声明 `stash_output` 的 overlay 还生成定制 Stash 覆写。Stash 没有 JS 运行时开关，两份 Stash 覆写把 `ruleOptionsEnable` 对应的可选分流做成覆写参数（`arguments-version: 1`），关闭时规则不再命中并隐藏策略组。参数名取策略组名中的小写字母数字（如 `microsoft`、`onedrive`、`telegram`）。Stash 覆写参数只能在带引号的字符串中引用、没有条件块，一个参数也只能替换成一种内容，因此参数值取 `hidden` 的 `true` / `false`：策略组写 `hidden: '${args.<参数>}'`，规则写 `'RULE-SET,<规则集>-${args.<参数>},<策略组>'`，`<规则集>-false` 是原规则集，`<规则集>-true` 指向不会命中的占位规则集 `Clash/Disabled.yaml`（关闭后流量按后续规则处理）。只有全部规则都是单一 `RULE-SET` 的可选组才会成为参数。默认全部开启，`⏱️ Speedtest` 在两份覆写中默认关闭；`disabled_by_default` 中属于可选分流的组改为该参数默认关闭，其余组仍会移除对应组、路由和候选引用，并清理失去引用的规则集。遇到 Stash 尚未支持的 overlay 字段会报错，避免静默遗漏。

Mihomo 与 Stash 的通用设置以 `Clash/General.yaml` 为共同上游：`clash.ini` 引入 General，生成 `Clash/Sample.yaml` 后派生 `Mihomo.yaml`、Mihomo JS 覆写和两份 Stash 覆写。Mihomo YAML 和 JS 按当次上游输出全部通用字段，新增字段无需修改生成器中的字段表；节点、策略组、规则集及路由等结构块仍按各自流程处理。Stash 沿用可共用的源字段（如 `mode`、`log-level`、`hosts`、`proxy-hosts`）并适配 DNS 等差异，不另设固定值。修改 General 已在 `sync-config.yml` 的 push 触发范围内；直接修改生成产物会在下次同步时被覆盖。私人 overlay 只叠加它声明的差异。

Stash DNS 在 [stash.py](config_sync/stash.py) 按 [Stash 内置 DNS 文档](https://stash.wiki/features/dns-server)适配，保留 Clash/Mihomo 源中的主 DNS、引导 DNS、私网/NTP/国内域名策略、节点域名 DNS 和 `fake-ip-filter`，不另选主 DNS。源中的 `respect-rules: true` 或普通解析器的 `#RULES` 转为 Stash 的 `follow-rule: true`；没有规则路由要求时保持 `false`。当前源使用 Cloudflare `https://1.1.1.1/dns-query#RULES`，Stash 输出同一 DoH 地址并开启 `follow-rule`，让 DNS 请求按现有规则出站。腾讯/阿里 DoH 仍用于国内域名和独立的 `proxy-server-nameserver`；后者不会跟随代理规则，避免节点域名解析递归。

Stash 官方 DNS 文档定义了 `#h3=true`，未提供 Mihomo 的 `#RULES` / `#策略名` 服务器后缀语法，转换时移除策略后缀、保留 HTTP/3 选项。`#RULES` 的功能由全局 `follow-rule` 适配，指定策略名的逐服务器路由不能等价保留；源配置混用跟随规则与直接出站的解析器时，也不能仅凭这个全局开关保证逐服务器等价。逗号拼接的 policy 键拆成独立域名；Stash 的 policy 按精确域名、通配域名、geosite 的优先级匹配，同级 geosite 使用配置顺序。Mihomo 的 `direct-nameserver` / `direct-nameserver-follow-policy` 没有 Stash 官方文档中的等价配置，因此不输出；对境外域名手动选择 DIRECT 时，两者可能使用不同解析器。DNS 子键中的监听、解析模式和缓存参数因未确认可等价沿用而省略；`ipv6`、`fallback`、`fallback-filter`、`fake-ip-range` 保留源设置。

Stash 通用字段的取舍以[官方配置样例](https://stash.wiki/configuration/example-config)、[主机名映射](https://stash.wiki/features/hosts)及相关功能文档为依据。LAN 代理、TCP 并发、TUN 和嗅探有明确功能证据，但未据此假定 Mihomo 同名 YAML 参数可等价生效；这些未获官方 YAML 文档确认的源参数暂不搬入覆写。省略字段不代表 Stash 缺少该能力，也不代表已证实字段被忽略。`proxies` 是主动省略的例外，使用户基础配置中的节点得以继承；`proxy-hosts` 是独立的代理域名映射字段，不与 `hosts` 合并。

源中的顶层 `ipv6` 和 DNS 的 `ipv6` 均按显式设置保留；「启用 Tunnel IPv6 路由」仍是客户端的隧道路由设置，参见[官方 IPv6 文档](https://stash.wiki/faq/ipv6-compatible)。

Stash 基座转换保留可沿用的源内容、注释与排版：境外 QUIC 改为 `PROTOCOL,QUIC` / `no-track`，Provider 健康检查交给策略组的 `interval: 600` / `lazy: true`。主要设置块使用 `#!replace`。

两份 Stash 覆写按子键合并 HTTP 设置。生成器将 Surge 模板的 `force-http-engine-hosts` 去重后写入 `http.force-http-engine`，保留域名和端口表达式，不复制示例证书、口令或模块域名。参见 [Stash 强制 HTTP 引擎文档](https://stash.wiki/http-engine/force-http-engine)。

自有 LAN 的下载地址由 `sync_config.txt` 的 Builtin Mapping 声明。生成器将 Fastly 的 LAN 分支地址固定为对应规则产物最后一次提交的版本，避免 CDN 分支缓存继续返回旧地址段；工作区产物未提交或无法取得 Git 历史时停止生成，不发布旧版本。Sync Rules 成功发布编译产物后会触发 Sync Config，未来上游修改会同步到新的不可变地址。其本地缓存文件名包含 `Surge/RULE-SET/LAN.list` 有效规则的摘要：地址段变化会生成新缓存路径，避免客户端继续载入旧 LAN 规则；仅修改注释或空行不会换版本。Mihomo、JS 和 Stash 继承同一地址与缓存路径。生成配置需要完整提交历史（`fetch-depth: 0`），工作流使用 `filter: blob:none`，历史文件内容按需读取。

## 规则同步

[sync_rules.py](sync_rules.py) 批量下载外部规则与镜像模块，双向同步带标签的成员与合集，然后生成 QX、Clash 和 sing-box 规则并清理过期产物。

### 上游清单

`sync_rules.txt` 支持 Surge、Clash、Module 段：

```text
URL,名称
DOMAIN-SET,URL,名称
URL,名称 #!remove=a.example,b.example
```

`DOMAIN-SET` 声明裸域名 / 域名后缀来源；转换后使用各平台相应语义。`#!remove` 从镜像中剔除指定域名，同名多来源合并去重。Module 段可覆盖 `#!name`、`#!desc`、`#!author`、`#!category`、`#!icon`、`#!arguments`。分类和图标保留在 Surge 模块，并同步到 Stash 顶层字段；Stash 将规则、重写、脚本及 MITM 中的参数占位符按默认值展开，不附带 Surge 参数编辑说明。同名来源合并时，描述性元数据取第一份，参数保留各来源的独有默认值、同名参数取第一份。

Surge 专有的 `extended-matching`、`pre-matching` 不带入 Clash 规则集。

Surge RULE-SET 的 `IP-CIDR`、`IP-CIDR6` 在来源导入时自动补齐缺失的 `no-resolve`；Streaming 同步后，对本地规则集执行同样处理，再派生其他平台。已有选项不重复添加，手工注释、顺序和换行保留；逻辑规则只在 CIDR 子规则内添加。

上游镜像按清单维护，直接编辑下载产物会被覆盖。遇到来源迁移，请修改清单；需要删除某个来源时显式删除条目，不把下载失败当成上游内容已删除。

### 通用合集双向同步

在成员文件中写一行 `### GenAI`，即可加入 `Surge/RULE-SET/GenAI.list`。其他已有合集也按相对路径命名，省略 `.list`。一个成员可以加入多个合集，每个标签单独一行。成员文件只有一个 `# >` 分节时，合集直接沿用该分节标题，不再用文件名包一层二级标题。

可以在成员文件或合集对应分节中增删规则。比如编辑 `GenAI.list` 的 `# Anthropic` 分节，会回写 `Anthropic.list` 并更新该成员加入的其他合集。没有标签指向的分节由合集单独维护。要解除同步，移除成员的对应标签，原分节即可作为手写内容保留或删除。上游镜像仍由下载清单维护，有 `### LOCAL RULES` 边界时可编辑其下方的本地规则。

同步按分节比较修改。两端对同一分节给出不同内容时，工作流会列出冲突并停止发布。统一该分节的内容后可再运行。push 或本地指定的 `SYNC_BASE_SHA` 用于辨别修改方向。定时或手动运行遇到上次尚未完成的差异时，先重跑对应的 push 任务，避免遗漏编辑。

通用合集与 Streaming 合集仅在受管分节间合并完全相同的裸 `DOMAIN` 和 `DOMAIN-SUFFIX` 规则。首次出现保留，后续位置用 `// @shared 规则类型 域名` 标明成员归属。反向同步时还原成员规则，首项移除后下一个成员自动接替。手写分节、带选项和注释的规则不参与。

### Streaming 双向同步

成员文件用以下标记声明是否参与总表、地区表：

```text
### Streaming
### Streaming US
```

优先修改服务成员文件。若只编辑 `Streaming.list` 或某个 `Streaming_<地区>.list`，生成器会先提取回成员，再重建合集；无地区标记和合并文件的全部 section 都会保留。

- push 通过 `SYNC_BASE_SHA`（事件 before）到实际检出 HEAD 的完整差异决定方向，`SYNC_EVENT_SHA` 验证触发提交仍在当前历史中，覆盖多提交与排队期间的新修改。
- 总表/地区表与对应成员同时修改且内容不一致时中止。先对齐两侧，或只保留一处编辑，再重新运行。
- push 的基准提交已经存在未完成的合集/成员差异时中止，防止上次失败留下的编辑被后续无关 push 或成员修改覆盖；先处理那次未完成的同步。
- 定时/手动 CI 不重新解释最后一次提交。如果下载前发现合集与成员已不一致，会停止，给对应 push 任务保留待处理编辑。
- 本地默认使用 HEAD 和工作区差异；多提交场景可显式运行 `SYNC_BASE_SHA=<基准提交> python3 .github/scripts/sync_rules.py`。

### 格式与二进制

| 产物 | 来源 / 处理 |
|---|---|
| `Quantumult/X/Filter/` | Surge 转换；跳过 QX 不支持的类型 |
| `Clash/RuleSet/` | Surge 转换或 Clash 段上游；保留各自 behavior |
| `sing-box/source/` | 转为 sing-box 规则集 JSON |
| `sing-box/rule-set/*.srs` | 官方 sing-box CLI 编译，版本固定 1.14.11 |
| `Clash/RuleSet/*.mrs` | 官方 mihomo CLI 编译 domain/ipcidr，版本固定 v1.19.36；classical 不编译为 MRS |

Mihomo 的 `PROCESS-NAME` 按名称精确匹配。与 Stash 共用的 YAML 将 OneDrive 和 Spark 的通配进程名转换为明确的程序名，sing-box 保留源规则的路径末段匹配。

仅给 Clash 追加的进程规则在 `sync_rules.txt` 的 `# >> Clash Process` 段维护，每行填写 Surge 源的相对名称、规则类型和进程名，例如 `App,PROCESS-NAME,ExampleApp`。兼容条目也写入 sing-box；进程名中的 `*`、`?` 按路径末段匹配。修改源文件的子目录时，应保留各子集唯一的输出名。

每个上游须至少包含一条符合声明格式的规则。已发布或仍被配置引用的 sing-box 集合若转换为空，任务会停止并保留上一次发布。下架时需同步撤掉配置引用。编译前确认 SRS 和 MRS 都有输入，并核对配置及覆写中的自有二进制引用。缺少来源时停止。两类编译均成功后才清理已下架且未引用的二进制文件。编译器版本、下载地址和 SHA-256 集中维护在 [toolchain.json](toolchain.json)，由 [setup-runtime](../actions/setup-runtime/action.yml) 调用 [install_cores.py](install_cores.py) 校验后安装；升级时一并更新官方校验值。Sync Config 和 Lint 都使用同一安装器执行 `sing-box check`，校验失败不能发布配置。

[state/rules_owned.json](state/rules_owned.json) 记录同步器实际管理的规则文件，清理只针对注册产物，包含 CIDR 的 `.txt` 伴生文件；手工文件仅有 `### fork from` 注释不会被认领或删除。

sing-box 的 `DOMAIN-WILDCARD` 按 [Surge 域名规则](https://manual.nssurge.com/rules/domain.html) 转为全域名匹配的 `domain_regex`，忽略大小写。`*` 可跨越点号，`?` 代表单个字符，也支持简单字符组。

同步器通过 [RIPEstat 宣告前缀](https://stat.ripe.net/docs/data-api/api-endpoints/announced-prefixes.html) 将 `IP-ASN` 转为 `ip_cidr`。每轮只查询一次各 ASN 的宣告，按[路由状态](https://stat.ripe.net/docs/data-api/api-endpoints/routing-status.html)排除其他 ASN 的更具体路由和多源宣告，再合并网段。BGP 快照与实时 ASN 数据库可能有差异。此转换仅影响 sing-box。

[state/singbox_asn.json](state/singbox_asn.json) 保存最近一次校验通过的网段，`_status` 记录最近成功校验的 UTC 日期和连续失败次数。RIPEstat 查询最多并发 3 个请求，每次同步累计限时 5 分钟。连续失败 3 次起在 Actions 标记警告。查询失败、快照时间不一致或子网列表达到接口的 50 条上限时，沿用该 ASN 的上次结果并告警。没有可用快照时停止发布。确认已撤销的宣告会从快照移除。离线转换仅读取快照。

## Surge / Stash 模块同步

Stash 转换器将省略 `extended-matching` 和嵌套条件中的 Surge 专有匹配选项记录为 `INFO`，保留原有逻辑结构。无法转换的规则或未知参数仍记录为 `WARN`。

`sync_rules.txt` 的 `# >> Module` 段由 `Sync Rules` 每日及变更时同步；转换在 Action 内完成，不依赖在线转换服务。格式映射参考 [Script-Hub](https://github.com/Script-Hub-Org/Script-Hub)，按 [Stash 官方 HTTP 重写](https://stash.wiki/http-engine/rewrite) 和 [脚本配置](https://stash.wiki/script/rewrite-requests)生成原生字段。

| 清单文件名 | 生成到 `Surge/Module/` |
|---|---|
| `Example` | `Example.sgmodule` 和 `Stash/Example.stoverride` |
| `Example.sgmodule` | 仅 `Example.sgmodule` |
| `Example.stoverride` | 仅 `Stash/Example.stoverride` |

Stash 转换模块统一存放在 `Surge/Module/Stash/`；两份面板覆写继续放在 `Pannel/`。

[去广告合集](../../Surge/README.md#去广告) 由 Sync Rules 与其他模块一同生成。在 `sync_rules.txt` 的 Module 段中，每行指向 `BlockAds.sgmodule`，首行设置标题、描述、作者等元数据。每个来源都要写 `#!app=应用名:域名关键字`，应用名决定开关、子参数前缀和各段小标题。关键字须覆盖该来源的全部 MITM 主机名。没有共同关键字的来源可用 `#!app=应用名:.`，仅参数化 MITM 主机名的最后一个点，保留原始请求正则。应用名重复、缺少开关或主机名未覆盖时停止生成。

规则、映射、重写和脚本通过[行级条件](https://manual.nssurge.com/profile/requirement.html)判断对应开关是否为大写 `NO`。来源已有条件时取交集并保留其前置或后置写法。保留脚本接收的原参数名。

Module 来源也支持 QX `.snippet`：先经 [qx_convert.py](module_sync/qx_convert.py) 转成 Surge 配置，再复用现有输出器。清单格式仍为 `URL,输出名 #!name=标题 #!category=分类`；例如 `BlockAds.sgmodule` 只生成 Surge 模块，不指定后缀仍同时生成两种格式。转换保留规则值、正则和顺序；四类域名规则的内置 REJECT 系列统一补上 `extended-matching`，增加 TLS SNI / HTTP Host 匹配。IPv4/IPv6 CIDR 的内置 REJECT 系列统一补上 `no-resolve`，不为未解析域名主动触发 DNS。已有标记不重复添加，DIRECT、代理、自定义策略以及 GEOIP/IP-ASN 保持来源设置，不额外添加 `pre-matching`。原生 Surge 模块继续保留上游参数。HTTP 200 拦截使用空响应映射，echo 脚本使用请求脚本返回模拟响应；只有能确认源码不读取请求正文（`$request` 仅以 `body`/`bodyBytes` 之外的固定属性出现）时，echo 路由才省略 `requires-body`，无法确认一律保留。未知可执行项中止同步，避免发布缺项配置。

Module 来源支持 Loon `.plugin`、`.lpx` 及可确认的 Loon 脚本语法，由 [loon_convert.py](module_sync/loon_convert.py) 调用同一固定版本、校验 SHA-256 的本地 Script-Hub 转换器。`original` 说明追加到 `desc`，`tag` 映射为 `category`（显式分类及清单覆盖优先），输出移除 `original`、`tag`、`loon_version`。Loon 的直链判定独立于 QX。默认情况下，每一处 `$done` 都是直接调用，且参数为仅含 `body`、`headers`、`url` 普通属性的对象字面量时（适配层对这类结果原样放行），保留上游直链；出现 `status`、`response`、展开、计算属性、别名、注释或字符串中的 `$done` 等任何无法确认的写法都继续适配。其余受支持脚本由 [loon_scripts.py](module_sync/loon_scripts.py) 和 [loon_runtime.js](module_sync/loon_runtime.js) 生成独立适配，保留原业务源码及原生二进制正文，归一完成回调的状态码和模拟响应结构；需要 WebAPI 时设置对应脚本引擎。取舍：直链脚本与原生 Loon 行为一致，不经过适配文件的同步异常兜底（见下文）。Loon 和 QX 各自管理适配文件归属，名称冲突在写入前拒绝；来源转换、远程 jq 依赖及全部 JS 准备完成后才写入产物。未知配置或 API 不静默发布。

可选 Loon 来源使用 `#!switch-query=true` 传递布尔开关查询串。只接受对象的脚本可用 `#!switch-query=object`，适配层按原键名将开关转换为布尔对象。若响应脚本依赖请求正文，可用 `#!request-body-path=/search/frontapi/search/list` 指定需要检查的接口。缺少文本请求正文时保留原响应，防止沃尔玛等应用将搜索结果当作推荐列表清空。这两种运行时适配会保留本地脚本包装。

QX 引用的 JS 先由 [qx_compat.py](module_sync/qx_compat.py) 保守检查兼容性：可确认仅使用共享接口和正文返回的脚本直接保留上游地址；涉及 QX 专属接口、echo 或无法确认的写法，才经 [qx_scripts.py](module_sync/qx_scripts.py) 和 [qx_runtime.js](module_sync/qx_runtime.js) 生成本地适配文件。判定不使用 App 名称或域名白名单。原生 Surge 来源继续引用上游脚本，不进入这条转换链。

按 [QX 脚本手册](https://github.com/crossutility/Quantumult-X/blob/3996c86d/mcp-script-manual.md) 从请求 URL 解析 `scheme` 和含查询参数的 `path`。请求脚本返回的相对路径限定在原站点。宿主提供安全数字时暴露数字 `sessionIndex`，回显阶段不提供该字段。

读取 `$request.bodyBytes` / `$response.bodyBytes` 的 QX 正文脚本自动启用 Surge `binary-body-mode`，Stash 对应 `binary-mode`。通用运行时显式读取宿主公开字段，保留非枚举属性及原型 getter；提供原始字节的 `bodyBytes` 与按需解码的 UTF-8 文本 `body`，仅访问字节时不生成文本，兼容同一脚本中的二进制和文本分支；二进制输出规范为 `Uint8Array`，保留切片范围，不修改上游 JS。识别基于宿主 API 访问，不按应用或域名定制。转换默认不输出 `max-size`，由客户端采用自身默认值；显式传入转换接口的正文上限仍可保留，原生 Surge 来源已有的设置不变。

适配文件放在 `Surge/Module/Scripts/`，按输出模块文件名去掉后缀并全部小写，混合来源的模块给 QX 适配文件加 `-qx` 后缀，避免和 Loon 适配文件重名。例如去广告合集同时使用 `blockads.js` 和 `blockads-qx.js`。同一格式的多个来源和执行阶段共用一个适配文件，原脚本正文逐字保留；运行时适配存储、通知、HTTP 请求、状态码和完成回调，不修改应用的净化或加密逻辑。脚本标签采用有效 `#!name` 加连续序号，例如 `哈啰出行去广告_1`、`哈啰出行去广告_2`；可选子项优先使用本行的 `#!name`，其他来源沿用合集标题，序号从 1 开始且不补零。同一原 JS 的请求/响应继续共享上下文命名空间。QX 与 Loon 适配文件共用同一段路由分派（定义在 [qx_scripts.py](module_sync/qx_scripts.py)）：先按脚本标签，再按执行阶段和唯一匹配的 URL 正则，正则开头的 `(?i)` 转为忽略大小写；无法唯一确定时原样放行。上游脚本同步抛出异常时，分派层只记录异常类型并放行一次（`$done({})`），避免请求挂起到脚本超时；脚本已完成后再抛出不会重复完成。

Surge 响应阶段缺少请求正文时，通用运行时可通过其稳定请求 ID 恢复本机缓存：最多 64 槽，180 秒有效，单条字符串请求正文不超过 256 KiB、请求头不超过 32 KiB（总占用上限约 20 MiB，与此前 16 槽 × 1 MiB 相当，槽位增多以减少并发请求互相覆盖）；同时核对完整 ID、脚本来源、URL 和方法。二进制请求正文不写入此缓存。响应阶段读到其他请求的记录时，未过期的保留，已过期的顺手清除，避免响应脚本从未执行的记录长期滞留。生成器按来源决定是否启用缓存：只有同一原 JS 同时存在请求和响应路由且不是二进制正文脚本时才启用，其余路由不读写存储。缓存不会写入仓库或日志，也不注入网络请求头；碰撞、过期、超限或缺少可确认的 ID 时不猜测关联。Stash 仅使用平台实际提供的请求正文或数字会话号，不假定其未获文档确认的 ID 行为。

源配置和全部次级 JS 均完成下载、兼容判定、转换及语法检查后才开始写入规则与模块；同步期间不执行第三方脚本。[state/qx_scripts_owned.json](state/qx_scripts_owned.json) 按完整 SHA-256 记录适配文件，只清理本转换器生成且内容未被手改的旧文件，保留其他脚本。切回上游直链或改名后，符合归属条件的旧包装文件会安全移除；名称小写化导致不同模块占用同一文件时中止，避免互相覆盖。

多个来源指向同一个输出文件时按清单顺序合并，不再互相覆盖。`name`、`desc`、`author`、`category` 等元信息取第一个条目，先应用它的行内 `#!key=value` 覆盖；后面的元信息不覆盖、不补齐。规则保持先后顺序并去重，MITM/强制 HTTP 域名合并，重名脚本自动加后缀。参数默认值属于执行配置：保留后续独有参数，同名参数取首个；Stash 使用这些默认值，Surge 继续保留参数占位符。

转换包括域名/IP/端口/逻辑规则、URL/Header/Body 重写（含 jq）、文本/Base64/tiny-gif Map Local、HTTP/cron 脚本、MITM 域名及强制 HTTP 引擎。`requires-body` 和 `binary-body-mode` 转为 Stash 字段，`engine=webview` 对应 Stash 3.6+ 的 `webkit`。Map Local 用原生 `http.mock`，不引入额外脚本。脚本 URL 保持上游来源，转换不保证脚本内部所有 Surge 专用 API 都能在 Stash 运行。

无法映射的配置会写入生成文件的 `# Not converted:` 注释并在 Action 中提示，不会伪造支持；Surge 的 `pre-matching`/`extended-matching` 不带入 Stash，这类规则参数省略提示只记录在 Action 日志，不写入覆写文件。未知参数、无效格式或来源下载失败会中止模块批次，保留上次产物。`http` 排在规则前，内部 MITM 排在重写与脚本前，依据 [Stash 官方示例](https://stash.wiki/configuration/example-config)。未列出的手工模块不参与清理。

<a name="私人-mihomo-gist"></a>

## Secret Gist publishing

[Sync Config](../workflows/sync-config.yml) builds the public [MySurge.conf](../../Surge/MySurge.conf) template from [Profile.conf](../../Surge/Profile.conf). It applies the group overrides, candidate insertions and extra groups from [myscript.overlay.json](templates/overlays/myscript.overlay.json), then the Surge changes in [mysurge.overlay.json](templates/overlays/mysurge.overlay.json). The `requirement` field preserves a native line directive when private subscriptions are added. YouTube, Netflix, Disney+ and HBO Max require `Mac16,10`. APNs is iOS-only. Shared icons come from [myscriptcolor.overlay.json](templates/overlays/myscriptcolor.overlay.json). The generator keeps Surge routing and strips the managed URL, API and controller settings, sample CA material and the commented module catalog. It omits an empty `[Script]` section. The public `[Proxy]` section lists direct first and retains the other built-in actions in source order. Keep device-specific settings local.

[Sync Mihomo Gist](../workflows/sync-mihomo-gist.yml) passes `--surge-base Surge/MySurge.conf` to the publisher. Follow the [setup instructions and example](README.md#generate-four-client-profiles-from-one-secret-gist) to create a Secret Gist. Anyone with the link can read its contents. Keep links, keys and certificates out of the public repository, logs and artifacts.

### Source and outputs

The publisher reads `Snell.conf` exactly as supplied. It never rewrites, restores or deletes this source. A missing or invalid source stops publication. Fix the source and rerun the workflow. Existing generated files cannot restore deleted nodes.

- `[Proxy]` requires at least one uniquely named Snell node with a server, port, `psk` and explicit version 4, 5 or 6. Optional fields include `user-key` (alias `userkey`), `reuse`, `tfo`, `udp-relay` and `underlying-proxy`. Use `true` or `false` for switches. Only version 6 accepts `mode` (`default` or `unshaped`).
- `[Proxy Group]` is optional. Only `select` subscriptions with an HTTPS `policy-path` are supported. The [Surge guide](../../Surge/README.md#generated-surge-profile) lists their destinations. Use `update-interval=-1` for manual updates.
- `[MITM]` is required and may remain empty. Only `surge.conf` receives the subscription and MITM settings. Duplicate sections, duplicate node names and `#!` directives fail validation.

| Output | Source and behavior |
|---|---|
| `surge.conf` | Merge native nodes, optional subscription groups and MITM settings into `Surge/MySurge.conf`. Preserve Surge relay names. |
| `mihomo.yaml` | Apply `myscript.overlay.json` to `Clash/Mihomo.yaml`. Remove groups and rules disabled by default. |
| `stash.yaml` | Render `Clash/Script/MyStash.stoverride` with its default options and local nodes. Strip override metadata and merge markers. |
| `sing-box.json` | Replace sample nodes in `sing-box/config.json` using validated Stash nodes, group order and region filters. Omit empty regions and route their rules through the main proxy. |

In `extra_pool_groups`, `insert_after` sets the group position. The optional `tag` adds a section comment to the generated Surge, YAML, Stash and JavaScript files and stays out of the policy settings.

All four clients use the relay names in `Snell.conf`. Surge inherits the six shared pools from `myscript.overlay.json`. The main `🇸🇱 Relay` uses `url-test` with a 50 ms tolerance. The five regional pools use `fallback`. All six test every 300 seconds when active, regardless of the network type. Mihomo and Stash use `dialer-proxy` for `underlying-proxy`. sing-box uses `detour` for relay dependencies and omits it for a plain direct outbound. The converter preserves leading zeros in text keys and keeps ports and switches typed.

### One-time migration

Before enabling native publishing on an existing Gist, the maintainer runs [`gist_sync.snell.migrate`](gist_sync/snell.py) locally on the previous `snell.yaml`. The converter checks that the generated native source parses back into the same ordered nodes. Review the result locally, then replace `snell.yaml` with `Snell.conf` in one commit against the same Gist revision. If the revision changes, repeat the conversion with the latest input. Scheduled runs never perform this migration.

Migration accepts a top-level `proxies` list of supported Snell nodes. Optional legacy groups must match the complete set of six recognized Relay selectors. Legacy rules may be empty or contain only `MATCH,DIRECT`. Providers, `mihomo-only` sections, custom groups or rules, unsupported fields and lossy conversions stop migration. Resolve these cases before switching. The legacy YAML publisher is available only when explicitly invoking the publisher without `--surge-base`.

### Validation and publication

The publisher checks node fields and policy references before writing. [Surge validation](gist_sync/surge.py) checks all candidate nodes for missing or circular relay dependencies and requires CA fields in pairs. Mihomo runs offline with synthetic external resources. Stash checks node and group dependencies. The pinned sing-box core checks the rendered JSON through `sing-box check -c stdin`. For local Surge validation, run `surge-cli --check Surge/MySurge.conf` on a Mac. Static validation does not exercise live subscriptions or routing.

All four outputs use one Gist revision. A validation failure leaves the published files untouched. The publisher skips unchanged content and pushes changes together in one fast-forward update. Concurrent changes trigger a fresh read and render. Three conflicts stop the run. Check Gist write access if publication returns HTTP 401.

## 下载、验证与发布

[_common.py](_common.py) 在一批来源全部成功后才返回给生成器。每份上游文本最多 32 MiB，分块读取并检查剩余时间。网络错误、408、429、5xx 和空响应最多尝试三次，共用一次下载时间预算。`Retry-After` 支持秒数和 HTTP 日期，最多等待 30 秒。真实 404 和编码错误不重试。空响应和无效内容不作为正常产物发布，错误日志隐藏 URL 中的凭证、查询参数和片段。共享写入工具支持日期归一化比较，避免仅日期变化产生空提交。

| 工作流 | 主要触发条件 | 发布前处理 |
|---|---|---|
| Lint Scripts | 配置、维护脚本、面板、清单与相关工作流变动；PR；手动 | 重新生成配置、共享验证、sing-box check；同一 ref 取消旧验证 |
| Sync Config | 主配置、平台基座、overlay 与生成器变动；master 的 Sync Rules / 🐳 成功后；手动 | 生成配置、共享验证、sing-box check |
| Sync Rules | Surge 规则、模块来源清单与同步器变动；每天 UTC 16:07；手动 | 同步、编译 SRS/MRS、验证 |
| Sync Mihomo Gist | Base or publisher changes, successful Sync Config runs, daily at 04:00 UTC, manual runs | Validate and publish `surge.conf`, `mihomo.yaml`, `stash.yaml` and `sing-box.json` from `Snell.conf` |
| snell-panel-ci | 面板目录或对应工作流变动 | 检查类型、构建、部署测试和 ShellCheck |
| 🐳 | 只允许手动触发 | 改写指定分支的提交信息，完成后触发 Sync Config |

自动触发的 Sync Config 按实际检出的提交复用成功记录。Sync Mihomo Gist 仅跳过同一提交已通过的公开配置和测试检查，仍会读取最新 Gist 并校验私人配置。缓存只包含公开提交号，手动运行、重跑和定时任务均执行完整检查。

Lint Scripts 在只读任务中校验 Script-Hub 解析器和哈啰上游脚本的 SHA-256，随后运行集成测试。若上游内容变动，请审查差异后更新对应校验值。离线测试未提供这两份文件时仍可跳过对应测试。

共享验证入口和依赖变动会触发相应同步工作流；测试变动始终触发 Lint，规则和模块测试另触发 Sync Rules，Gist 测试另触发 Sync Mihomo Gist。完整路径过滤以 [workflows/](../workflows/) 为准；面板修改不再无关地触发全部模块下载。

三个同步任务和既有手动历史工作流共用 `push-master`，启用 `queue: max`。任务捕获生成输入后再验证发布；远端仅发生明确无关的文档等修改时有限重试，输入或产物发生变化则停止，要求重新生成。推送前确认远端仍为本地提交祖先，并绑定已校验的远端 SHA，避免在竞态中覆盖变化。自动生成提交不依赖再次触发 push CI，因此每个发布任务都在提交前运行 [validate.py](validate.py)。

工作流设置 job 超时，第三方 Action 固定到提交，由 Dependabot 提醒更新。Lint 保留广泛的脚本/测试覆盖以防漏验，通过取消同一 ref 的旧运行减少重复。定时规则和模块任务错峰，但 GitHub 不保证准点；Gist 保留北京时间中午 12 点。手动 🐳 历史维护保留祖先已全部完成清理的前缀，只改写其后的提交，并使用租约保护；普通同步不执行历史改写。当前客户端 URL 保持原样，大产物迁移到独立发布分支涉及 URL 迁移，暂不自动执行。

修改转换或检测逻辑时，在 [tests/](../tests/) 增加对应行为的回归样例，再执行验证。模拟测试覆盖边界行为；实际客户端兼容性、节点可用性和第三方接口变化仍需结合运行结果判断。
