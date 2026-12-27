# Team Builder v0.9.1: upgrade, direct messages and recovery

Use this guide for an existing Linux AMD64 v0.9.0 installation with a stock
OpenCode worker. The [release](https://github.com/tengso/triflection-team-builder/releases/tag/v0.9.1)
includes the installer, image pins and checksums. [CI](https://github.com/tengso/triflection-team-builder/actions/runs/52032356015)
tested the six images before promotion. Image revision labels identify the
build commit, not the later installer commit that records their digests.

## Decide who may send DMs

| Mode | Additional senders beyond the registered owner and eligible siblings |
| --- | --- |
| `owner-only` | None. Default; also removes an existing additional grant. |
| `team-owner` | The configured human team owner, for eligible Hermes and OpenCode agents. |
| `community` | Verified current community members, for eligible Hermes agents only. |

The registered owner can be another agent. The new mode does not transfer
ownership, authorize owner control commands, or extend Git or host permissions.
COA and release/deployment agents cannot receive the additional grants. Do not
give community-wide access to an agent with sensitive tools. See the
[policy details](../../packaging/community-dms.md) and [PR #11](https://github.com/tengso/triflection-team-builder/pull/11).

## Stage and back up

Run as the installation operator in the active Team Builder virtual environment.
Set STATE to the absolute installation state directory and BACKUP to a new
private directory outside it. Start in a directory containing only the three
downloaded release files. Check the target host, free disk, memory, agent list,
current grants and existing image pins. Keep the prior wheel and images locally.

```sh
set -eu
umask 077
export TEAM_BUILDER_STATE_DIR="${STATE:?Set the absolute state directory}"
: "${BACKUP:?Choose a new private backup directory}"
sha256sum -c SHA256SUMS
team-builder agent list
for name in buzz hermes opencode; do
  docker pull "$(jq -er --arg name "$name" '.[$name]' images.json)"
done
mkdir -m 700 "$BACKUP"
cp "$STATE/config.json" "$STATE/compose.yaml" "$BACKUP/"
if test -f "$STATE/community-dms.json"; then
  cp "$STATE/community-dms.json" "$BACKUP/"
fi
```

Schedule downtime. A worker recreation interrupts active turns. Stop the team,
verify the agents and core services have stopped, and take a consistent backup:

```sh
team-builder stop --keep-apps
team-builder backup --output "$BACKUP/data"
(
  cd "$BACKUP"/data/*/
  jq -r '.files | to_entries[] | [.value,.key] | join("  ")' manifest.json | sha256sum -c -
  for f in *.tgz; do tar tzf "$f" >/dev/null; done
)
```

With PostgreSQL stopped, verify the database volume is included. If the
backup fails, start the old team and investigate. Never commit the backup,
live configuration, raw logs, environment files or identities.

## Upgrade

For the standard Compose layout, start the existing data services before the
relay. The full upgrade updates the manager and Hermes workers. Optional
harnesses retain their pins unless explicitly upgraded. The OpenCode image
selection applies to **all** OpenCode agents. A customized worker needs a
separately verified rebuild, not the stock image command below.

```sh
python -m pip install --upgrade ./buzz_team_builder-0.9.1-py3-none-any.whl
python -m pip check
docker compose -f "$STATE/compose.yaml" up -d --wait postgres redis minio
team-builder upgrade --relay
team-builder upgrade
team-builder upgrade --harness opencode --image "$(jq -er .opencode images.json)"
team-builder agent list
```

Only after authorization, grant the named agent team-owner access. Replace
`ada` with the intended agent ID. Use the installed wheel's Python interpreter.

```sh
python -m team_builder.dm_policy "$STATE" team-owner ada
docker compose -f "$STATE/compose.yaml" restart manager
docker compose -f "$STATE/compose.yaml" up -d --no-deps --wait manager
```

## Acceptance and diagnosis

1. Confirm the relay, manager and running workers are healthy and use the
   expected images. Compare agent identities, memberships, models, settings
   and unrelated grants with the pre-upgrade snapshot. Check dashboard and relay.
2. Confirm the intended worker received the team-owner grant, not the community
   grant. Check only the relevant flags; never print the worker environment.
3. From the human team owner, send a fresh, harmless DM. Verify a threaded
   reply from the correct agent. A healthy container or a successful channel
   mention alone does not prove that DM delivery works.
4. If the message is stored but no turn starts, check the client recipient
   tag, registered owner versus team owner, signed roster and DM membership,
   manager reconciliation and worker version. If a turn starts but no reply
   appears, check ACP, provider availability and relay connectivity separately.

## Revoke or roll back

To revoke the additional grant, run the policy command with `owner-only`
instead of `team-owner`, restart the manager and verify the worker reconciled.
If it did not, stop the affected worker until the grant is removed.

For a failed version rollout, stop the team, preserve failure evidence
privately, reinstall the prior verified wheel, and restore the saved
`config.json`, `compose.yaml` and DM policy as one matching set. If the
policy was absent before the rollout, remove only the newly created grant.
Run `team-builder start`, then repeat the acceptance checks against the old
pins. Do not overwrite a live registry, delete volumes or restore old messages
as a routine binary rollback. Full data restoration is a separate recovery
decision; see the [operations guide](../user-guide.md#8-operations).
