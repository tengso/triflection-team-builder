# Operator-managed DM policies

For current installations, use the [v0.9.1 operator runbook](../docs/runbooks/team-owner-dms-0.9.1.md).
The compatibility build below is historical and is not needed for v0.9.1.

The default `owner-only` retains Buzz's existing agent-owner and sibling
rules. `team-owner` additionally admits ordinary, signed DMs from the
configured team owner on Hermes or OpenCode. It does not transfer agent
ownership or confer control-command rights. The grant pins the agent ID,
public key, harness, relay and human owner. A signed current roster and a
matching private, hidden, two-party DM are still required. COA and release
agents cannot opt in. `community` remains Hermes-only (legacy alias: `enable`).

Use the matching manager and worker build. Older workers ignore the new
setting rather than interpreting it as community-wide access. From the
operator checkout, with STATE set to the installation state directory:

    PYTHONPATH=src python -m team_builder.dm_policy "$STATE" team-owner ada
    docker compose -f "$STATE/compose.yaml" restart manager

Verify the worker reconciled and only the intended grant is present.
Send a fresh DM from the team owner; previous messages are not replayed.
Revoke with `owner-only ada` (legacy alias: `disable ada`) and reconcile
again. Never set either grant in an image or an agent-editable file.

## Community DMs for Hermes

The browser change in buzz-app daf0527d discovers team identities and tags
one-to-one messages. Discovery is not permission. The additional ACP path
requires anyone mode, the pinned relay, a signed current roster and matching
private hidden DM metadata and membership. Owner rules remain intact.
Do not grant this to agents with sensitive tools or data: the agent retains
its ordinary capabilities when responding to a community member.

## Build the 0.8.18 compatibility image

Normal source builds apply all three Buzz patches via prepare_images.py.
For the compatibility build use a clean checkout, Rust 1.95, Linux amd64
target and the original Hermes digest pinned in Dockerfile.community-dm.
From the Team Builder root (set BUZZ_SRC to a local block/buzz clone):

    set -eo pipefail
    stage=$(mktemp -d)
    git -C "$BUZZ_SRC" archive c045321a7fb3ca8939f28519ce7a555a6f597728 | tar xf - -C "$stage"
    for p in external-community internal-relay community-dm; do
      (cd "$stage"; git apply -) < "packaging/patches/buzz-$p.patch"
    done
    export SQLX_OFFLINE=true CARGO_TARGET_DIR="$stage/target"
    (cd "$stage"; cargo test --locked -p buzz-acp --lib &&
      cargo build --locked --release --target x86_64-unknown-linux-gnu -p buzz-acp --bin buzz-acp --config profile.release.lto=false --config profile.release.codegen-units=16)
    mkdir "$stage/context"
    strip -o "$stage/context/buzz-acp" "$stage/target/x86_64-unknown-linux-gnu/release/buzz-acp"
    git archive HEAD src/team_builder/worker.py src/team_builder/runtime.py src/team_builder/dm_policy.py packaging/Dockerfile.community-dm | tar xf - -C "$stage/context"
    docker build -f "$stage/context/packaging/Dockerfile.community-dm" -t "$TAG" "$stage/context"
    docker image inspect --format '{{.Id}}' "$TAG"

Use a fresh tag for every build. Promote the tested image itself with
docker save/load and compare image IDs on both hosts. Do not rebuild for
promotion. Preserve the existing browser bundle and record the old runtime
image before changing either. Deploy the browser with the target gateway
settings, never a dev-specific endpoint.

## Apply on the authorized host

Use a maintenance window. Run as installation owner with the Team Builder
venv active, STATE set to the absolute state directory and the checkout
at the tested commit. Verify a private backup first. If active volumes
change during backup, stop the team, back up, then start it again.

    team-builder backup --state-dir "$STATE"
    PYTHONPATH=src python -m team_builder.dm_policy "$STATE" enable peggie
    team-builder upgrade --state-dir "$STATE" --runtime-image "$TAG"
    team-builder agent list --state-dir "$STATE"

The host file community-dms.json binds ID, agent public key and relay.
Missing or mismatched grants are ignored. COA, deployment/release agents
and non-Hermes workers are excluded. Never set the relay flag image-wide.
Verify healthy workers and check only BUZZ_ACP_COMMUNITY_DM_RELAY in each
managed/env.json: it must match the configured relay for Peggie and be
absent elsewhere. Never print whole environment files. Send a unique tagged
DM and verify a signed reply referencing it. Check ordinary channels too.

## Revoke or roll back

    PYTHONPATH=src python -m team_builder.dm_policy "$STATE" disable peggie
    docker compose -f "$STATE/compose.yaml" restart manager
    docker compose -f "$STATE/compose.yaml" up -d --no-deps --wait manager

Changes take effect after worker reconciliation, not when the file is saved.
Verify removal from the managed bundle and worker restart. If necessary
stop the affected worker until reconciliation succeeds. To revert the
release, run the same full upgrade command with the recorded previous
image and restore the previous browser bundle. Keep the state backup private.
