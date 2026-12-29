# 自定义与自动更新

配置、规则及模块通过 Raw 地址导入，无需运行本目录脚本。各平台入口见[仓库首页](../../README.md)。

## 常用入口

| 要修改的内容 | 维护位置 |
|---|---|
| 客户端生成设置 | [sync_config.txt](sync_config.txt) 和 [templates/](templates/) |
| 规则来源、去广告合集和独立模块 | [sync_rules.txt](sync_rules.txt) |
| 工作流、测试和本地命令 | [维护指南](MAINTENANCE.md#目录约定) |

## 自动更新

| 内容 | 更新时间（北京时间） |
|---|---|
| 分流规则与模块（含去广告合集） | 每日 00:07，以及仓库内相关配置变更后 |
| 各客户端配置 | 主配置或相关设置变更后 |
| 私人 Gist 配置 | 每日 12:00、配置更新成功后或手动运行 |

GitHub 定时任务可能延迟，客户端需刷新远程资源。同步失败时保留已发布版本，运行结果见 [Actions](https://github.com/HotKids/Rules/actions)。

## 自建仓库

Fork 本仓库并启用 GitHub Actions，按需调整订阅、策略及模块。生成文件的直接修改会被后续同步覆盖，源文件位置及操作方法见[维护指南](MAINTENANCE.md)。

手动更新时，在 Actions 页面选择对应任务并点击 **Run workflow**。

<a name="生成私人-mihomo--stash--sing-box-配置"></a>

<a name="generate-four-client-profiles-from-one-secret-gist"></a>

## 用一个 Gist 生成四份配置

[Sync Mihomo Gist](../workflows/sync-mihomo-gist.yml) 从私密 Gist 读取 **`Snell.conf`**（首字母大写），在同一个 Gist 中生成以下文件。日常只需修改 `Snell.conf`，直接改动生成的文件会在下次同步时被覆盖。

| 客户端 | 导入文件 | 配置来源 |
|---|---|---|
| Surge | `surge.conf` | [MySurge 模板](../../Surge/README.md#自动生成-mysurge-配置) 加上节点及可选的本机控制、Ponte 设备组、订阅和 MITM 设置 |
| Mihomo | `mihomo.yaml` | [Mihomo.yaml](../../Clash/Mihomo.yaml) 应用 [MyScript 覆写](templates/overlays/myscript.overlay.json)，默认开启局域网代理共享，DNS 监听 `0.0.0.0:1053` |
| Stash | `stash.yaml` | 按 [MyStash](../../Clash/Script/MyStash.stoverride) 的默认参数生成完整配置，可直接导入 |
| sing-box | `sing-box.json` | 使用 [sing-box 模板](../../sing-box/README.md#从私密-gist-同步)，沿用 MyStash 的地区筛选条件 |

**请妥善保管 Gist 和 Raw 链接。** 任何持有[私密 Gist 链接](https://docs.github.com/en/get-started/writing-on-github/editing-and-sharing-content-with-gists/creating-gists#about-gists)的人都能查看文件及其历史记录。建议将 CA 证书和密码保留在设备上。

1. 创建私密 Gist（Secret gist），按下方示例新建 `Snell.conf`，将示例节点替换为自己的节点。已使用 `snell.yaml` 的用户请先[迁移旧版节点配置](MAINTENANCE.md#迁移旧版节点配置)。
2. 在仓库的 **Settings → Secrets and variables → Actions** 中添加两个仓库密钥。`MIHOMO_GIST_ID` 填写 Gist ID，`GIST_TOKEN` 填写具有 `gist` 权限的个人访问令牌（classic）。已设置的密钥可继续使用。
3. 在 Actions 中手动运行 **Sync Mihomo Gist**。成功后，将上表中对应文件的 Raw 地址导入客户端。

```ini
[Proxy]
HK Pro = snell, relay.example.invalid, 443, psk=example-only-key, version=6
HK01 = snell, hk.example.invalid, 443, psk=example-only-key, version=6, underlying-proxy="🇸🇱 Relay"

[Proxy Group]

[MITM]
```

示例中的 `HK Pro` 是中转节点，`HK01` 通过 `🇸🇱 Relay` 使用它。只用一个节点时，可以只保留 `HK01` 并删除 `, underlying-proxy="🇸🇱 Relay"`。`[Proxy]` 至少需要一个 Snell 节点。

`[General]` 和 `[Proxy Group]` 可省略，分别用于本机 API 和控制器设置，以及 Ponte 设备组和订阅组。`[MITM]` 可留空，须保留标题。Mihomo、Stash 和 sing-box 只读取 `[Proxy]` 中的节点。详见 [Surge 个人设置](../../Surge/README.md#snellconf-中的个人设置)和[发布校验](MAINTENANCE.md#校验与发布)。

修改 Gist 后不会立即触发同步。工作流在北京时间每天 12:00、**Sync Config** 成功后或仓库相关文件变更时运行。如需立即生成新配置，请手动运行 **Sync Mihomo Gist**。Surge 导入 `surge.conf` 后，主配置的自动更新间隔为 24 小时，外部订阅仍需手动刷新。
