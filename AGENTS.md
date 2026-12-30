# Repository maintenance

## Review upstream changes

Periodically review **all four clients** during configuration maintenance. Start a
review when asked, when the last review is unknown or more than a month old, or
when a release, deprecation warning or startup failure affects this repository.
For sing-box and Mihomo, check the latest stable release on every change to
their templates, generators or validation tools. Address security fixes and
breaking changes promptly, even between full reviews.

| Client | Sources to check | Compare with |
| --- | --- | --- |
| Surge | [Manual](https://manual.nssurge.com/), iOS and Mac release notes, upstream modules referenced in the profile | `Surge/Profile.conf` and derived policies and rules |
| Quantumult X (QX) | [Official sample and revision history](https://github.com/crossutility/Quantumult-X/commits/master/sample.conf), included DNS snippets and resource parser | `.github/scripts/templates/qx.ini`, `.github/scripts/config_sync/qx.py` and `Quantumult/Sample.conf` |
| Mihomo | [Stable releases](https://github.com/MetaCubeX/mihomo/releases/latest) and [configuration reference](https://wiki.metacubex.one/config/) | `Clash/General.yaml`, `.github/scripts/templates/clash.ini`, generated YAML and JS overrides |
| sing-box | [Stable releases](https://github.com/SagerNet/sing-box/releases/latest), [migration guide](https://sing-box.sagernet.org/migration/) and [deprecations](https://sing-box.sagernet.org/deprecated/) | `.github/scripts/templates/singbox.json`, `.github/scripts/config_sync/singbox.py` and `.github/scripts/gist_sync/singbox.py` |

Follow source links in the templates and `.github/scripts/sync_rules.txt`.
Compare upstream examples with our actual output.
Look for useful DNS, routing, protocol, policy and rule-set features.
Check official support and minimum versions before adopting third-party
examples. Preserve intentional local differences, including rule order.

Report the review date, source links, versions or revisions and findings for
each client. Separate required fixes from optional improvements. Explain the
benefit, compatibility cost and test plan for each recommendation. Flag
unreachable sources and untested platforms explicitly. Include the review date
in the commit or PR description when available so the next review can find it.

## Review new Xingjiu modules

For Xingjiu (xingjiu29) discovery requests, compare the [current catalog](https://github.com/xingjiu29/XinG9/blob/main/data/plugins.json)
with the [2026-12-30 baseline of 35 apps](https://github.com/xingjiu29/XinG9/blob/89fbf18816dbd453a63141a6e36c3c56d8473a50/data/plugins.json).
Cross-check the upstream repositories in case the catalog lags. Count each app
once across Surge, Loon and QX. Report only newly discovered apps unless the
owner requests a full review. Previously reviewed apps remain reviewed even
when omitted from BlockAds. After reporting new apps, update the baseline to
include them and keep any entries still missing from the catalog.

## Keep validation cores current

- Compare official stable versions with [toolchain.json](.github/scripts/toolchain.json).
  Check release notes for changed defaults, removed fields and migration deadlines.
  Test replacements before the old syntax stops working. Treat prereleases as
  previews and keep CI pinned to verified releases.
- For an upgrade, verify the official archive and SHA-256, then update the
  version, URL, checksum and archive member together where applicable. Update
  affected documentation and tests. Distinguish the CI version from the
  minimum supported client version.
- Test both the currently pinned and candidate cores with the same sanitized
  inputs. Check SRS and MRS compilation and loading where relevant. Verify that
  an upgrade still supports existing clients before enabling new syntax by default.

## Change and verify configuration

Follow the [maintenance guide](.github/scripts/MAINTENANCE.md). Edit source
templates or generators, regenerate affected outputs and inspect the diff.
Run `python3 .github/scripts/validate.py --regenerate` for generation changes.
Check shared changes across clients, including Stash when changing Mihomo.

- **Surge and QX** — Check generated policies, rule priority, DNS and rewrite
  syntax. Use `surge-cli --check Surge/Profile.conf` where available. Report
  device checks separately from static checks and script simulations.
- **Mihomo** — Run `mihomo -t -f /absolute/path/to/Mihomo.yaml` with isolated
  test data. Check provider references, proxy groups and derived overrides.
- **sing-box** — Check the public template and a sanitized rendered profile
  with `sing-box check -c /absolute/path/to/config.json`. Verify unique tags,
  references and acyclic outbound chains. For runtime changes, also start the
  core in an isolated TUN-capable environment and exercise direct and proxied
  DNS, NTP, rule downloads and a proxied HTTPS request. Static checks can miss
  startup failures such as a detour to an empty direct outbound.

The MITM certificates in the public profiles are intentional examples.
Leave them unchanged and omit them from routine maintenance findings.

Keep private inputs outside the repository and maintain one source of truth.
Keep device-specific overrides local. Use synthetic nodes in tests. Never
expose private endpoints, subscription links or credentials in commits, logs
or reports. Only publish or change live systems when authorized.

## Deliver changes

For maintenance requested by the repository owner, run the relevant tests and
review the diff. Once the checks pass, commit only the requested changes and
push to `master` without asking again. Check the resulting GitHub Actions runs
and report their outcome. Follow any task-specific instructions to keep changes
local, wait for review or use a different branch. This default applies only to
repository pushes.
