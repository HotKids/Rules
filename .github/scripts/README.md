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

## Generate four client profiles from one Secret Gist

[Sync Mihomo Gist](../workflows/sync-mihomo-gist.yml) reads **`Snell.conf`** (capital S) and publishes `surge.conf`, `mihomo.yaml`, `stash.yaml` and `sing-box.json` in the same Gist. Edit only `Snell.conf`. The next sync replaces edits to generated files.

Anyone with the [Secret Gist URL](https://docs.github.com/en/get-started/writing-on-github/editing-and-sharing-content-with-gists/creating-gists#about-gists) can read the files and their history. Treat the Gist and raw URLs as sensitive. Keep the CA and its passphrase on your device whenever possible.

1. Create `Snell.conf` using the example below. Replace the synthetic node with your own Snell settings. For an existing YAML source, follow the [one-time migration](MAINTENANCE.md#one-time-migration) first.
2. Under **Settings → Secrets and variables → Actions**, set `MIHOMO_GIST_ID` to the Gist ID and `GIST_TOKEN` to a classic personal access token with the `gist` scope. Existing installations can reuse these secrets.
3. Run **Sync Mihomo Gist** and import the raw URL of each generated file into the corresponding client. Editing the Gist alone does not trigger a run. The workflow runs after **Sync Config** succeeds, on relevant repository changes, and daily at 12:00 Beijing time. Run it manually for immediate updates.

```ini
[Proxy]
HK01 = snell, hk.example.invalid, 443, psk=example-only-key, version=6

[Proxy Group]

[MITM]
```

`[Proxy]` needs at least one Snell node. `[Proxy Group]` is optional and accepts only Surge `select` subscriptions with an HTTPS `policy-path`. Keep the `[MITM]` heading even when empty. See [Surge settings](../../Surge/README.md#generated-surge-profile) and the [publication checks](MAINTENANCE.md#secret-gist-publishing).
