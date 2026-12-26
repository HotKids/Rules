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

## 生成私人 Mihomo / Stash / sing-box 配置

只需在同一私密 Gist 维护 **`snell.yaml`**。[Sync Mihomo Gist](../workflows/sync-mihomo-gist.yml) 自动生成 `mihomo.yaml`、`stash.yaml` 和 `sing-box.json`。更新节点时请修改源文件，直接修改生成文件会在下次同步时被覆盖。

1. 在私密 Gist 的 `snell.yaml` 中填写顶层 `proxies` 或内联 Provider，参见 [Snell v6 示例](../../sing-box/README.md#从私密-gist-同步)。
2. 在仓库 **Settings → Secrets and variables → Actions** 添加 `MIHOMO_GIST_ID`（Gist ID）与 `GIST_TOKEN`（具有 `gist` 权限的 classic PAT）。已配置的仓库沿用原值。
3. 运行 **Sync Mihomo Gist**，将生成文件的 Raw 地址分别导入客户端。编辑 Gist 不触发同步，可手动运行或等待每日北京时间 12:00 的定时任务。

Mihomo 和 Stash 使用共享的本地节点及 HTTP Provider。sing-box 只转换本地 Snell 节点。若没有本地 Snell 节点，首次同步跳过 `sing-box.json`，已有该文件时停止发布，避免覆盖现有配置。

首次切换时，旧 `mihomo.yaml` 的独立订阅和非 Snell 节点自动迁入 `snell.yaml` 的 `mihomo-only` 区域（如有）。原有 Snell 节点以共享列表为准。详见 [同步和迁移说明](MAINTENANCE.md#私人-mihomo-gist)。
