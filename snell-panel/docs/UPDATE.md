# Update

Run `./update.sh` from `snell-panel` to update the checkout, install dependencies, apply remote D1 migrations, build the panel and deploy the Worker. The local D1 binding is reused.

## First update from an older deploy script

Older scripts stored the D1 UUID in the tracked Wrangler template and may stop before fetching the new updater. From the old checkout’s `snell-panel` directory, fetch the repository and run the matching migration helper. It copies the binding to `apps/server/wrangler.local.jsonc` and restores only the uncommitted database ID in the template. Keep this local file on the deployment machine.

```bash
git fetch origin master
(cd scripts && git show FETCH_HEAD:snell-panel/scripts/deployment-config.cjs | node --input-type=commonjs - migrate)
git diff -- apps/server/wrangler.jsonc
git status --short
```

If other settings were edited, save those changes in your branch or stash the tracked changes and reapply them after pulling. Leave the generated local configuration in place. If the ID itself was staged, unstage just its change and run the migration helper again. Once ready, run `git pull --rebase origin master` and `./update.sh`.

For a deployment extracted outside Git, `UPDATE_REPO_URL` prepares a separate clone before switching the existing panel path to it. Recognized upstream templates inherit the new defaults; custom templates are preserved as working-tree changes for review. The original deployment directory is kept as a backup.
