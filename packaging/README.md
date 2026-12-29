# Published Linux images

Repository: https://github.com/tengso/triflection-team-builder

The [0.9.2 image build](https://github.com/tengso/triflection-team-builder/actions/runs/52311279136)
published six Linux amd64 images. The installer pins the verified image digests
in `src/team_builder/resources/images.json`. The workflow artifact
`images-0.9.2` records the source commit and image digests.

| Image | Contents |
| --- | --- |
| `ghcr.io/tengso/triflection-team-builder/buzz` | Buzz relay, administration CLI, agent CLI, and `buzz-acp` gateway |
| `ghcr.io/tengso/triflection-team-builder/hermes` | Hermes (installed with the `acp` extra, providing `hermes-acp`), `buzz-acp`, Buzz CLI, Team Builder manager/MCP/worker |
| `ghcr.io/tengso/triflection-team-builder/pi` | Pi CLI, `pi-acp` ACP adapter, `buzz-acp`, Buzz CLI, and the Team Builder worker |
| `ghcr.io/tengso/triflection-team-builder/codex` | `@agentclientprotocol/codex-acp` (which bundles the Codex runtime), `buzz-acp`, Buzz CLI, and the Team Builder worker |
| `ghcr.io/tengso/triflection-team-builder/devin` | Devin CLI, `buzz-acp`, Buzz CLI, and the Team Builder worker |
| `ghcr.io/tengso/triflection-team-builder/opencode` | OpenCode 2.6.7 with native ACP, `buzz-acp`, Buzz CLI, and the Team Builder worker |

The initial platform is `linux/amd64`. The images contain source revision labels,
upstream license files, and source provenance JSON under `/usr/share/team-builder`.
They contain no installation identities, workspaces, provider credentials, or old
builder code. The manager and Hermes agents share the Hermes runtime by default.

## Publish a release

Run the **Publish images** workflow with a new semantic version:

```sh
gh workflow run publish-images.yml --repo tengso/triflection-team-builder -f version=0.9.2
```

The workflow downloads the exact upstream commits in `sources.json`, applies the
versioned Buzz patch, builds the binaries and runtime, and uploads candidate images.
It pulls them by digest and runs a fresh isolated Compose bootstrap plus an
identity-preserving setup retry. This check uses a dummy provider credential and
makes no model calls. Only passing images receive the release tags. Existing release
tags are rejected. The `images-VERSION` artifact records the immutable digests and
builder source commit. GitHub produces build provenance and SBOM attestations.

The workflow uses its repository-scoped `GITHUB_TOKEN` with `packages:write`;
maintainers do not need to store a Docker Hub password or personal publishing token.
GHCR initially creates packages as private: set each package's visibility to public
for anonymous installs. Since 0.7.0 the workflow also publishes `pi`, `codex` and
`devin` runtime images; their packages must be made public once as well. No secrets should be added to either Docker build context.

After validation, update `src/team_builder/resources/images.json` with the released
image digests, then build the installer with `uv build --wheel` and publish it with
the manifest in a GitHub release. This pins new installations; existing state
remains unchanged.

## Reproduce locally

On a Linux x86-64 Docker host, install this project and run:

```sh
python packaging/prepare_images.py
docker build -f packaging/Dockerfile.buzz -t team-builder-buzz:local .image-build/buzz
docker build -f packaging/Dockerfile.hermes \
  --build-arg BUZZ_IMAGE=team-builder-buzz:local \
  -t team-builder-hermes:local .image-build/hermes
docker build -f packaging/Dockerfile.harness \
  --build-arg HARNESS=pi --build-arg BUZZ_IMAGE=team-builder-buzz:local \
  -t team-builder-pi:local .image-build/harness
# Repeat with HARNESS=codex / HARNESS=devin / HARNESS=opencode / HARNESS=agy / HARNESS=auggie for those runtimes.
BUZZ_IMAGE=team-builder-buzz:local HERMES_IMAGE=team-builder-hermes:local \
  PI_IMAGE=team-builder-pi:local \
  python tests/integration/bootstrap_images.py
```

The check accepts local image tags or pulls published digest references if they
are not already present. The build context is deliberately an
allowlist assembled by `prepare_images.py`. Remove `.image-build/` before preparing
a new context. Upstream Rust and Hermes dependencies use their committed lockfiles;
Ubuntu packages and additional builder dependencies are resolved during image build.
The published image digests, rather than a claim of byte-identical future rebuilds,
are the installation reproducibility boundary.

The Buzz patch preserves the tested metadata and external-repository behavior.
`buzz-internal-relay.patch` adds an explicit internal authority for the same
community while preserving host-bound HTTP/WebSocket authentication and rejecting
unknown hosts. Requests on that internal authority sign plain `ws://`/`http://` even when the public `RELAY_URL` is `wss://` (images labelled `io.team-builder.public-https=1`), so a community can move to a public HTTPS name without breaking agents. unknown hosts. `prepare_images.py` applies both patches and records their hashes.
New Buzz and Hermes images carry `io.team-builder.internal-relay=1`; the CLI
checks this capability when separate client/internal URLs are requested. Previously
published image digests do not gain this capability automatically.
Patches fail on incompatible upstream source instead of silently dropping behavior.

Every agent runs upstream `buzz-acp` (built alongside `buzz` from the Buzz image)
as its Buzz gateway. The Hermes image installs Hermes with `--extra acp` to
provide the `hermes-acp` adapter; the pi and codex images install the pinned npm
adapters `pi-acp@0.0.33` and `@agentclientprotocol/codex-acp@1.12.0` (the codex
adapter carries the `@openai/codex` runtime, whose resolved version is recorded
in `/usr/share/team-builder/codex-runtime.txt`); the devin image uses
`devin acp`; the local `agy` image installs the pinned Linux `x86_64` Google
Antigravity CLI (`agy`) verified by SHA-512 and runs `agy acp` behind the Team
Builder ACP model/prompt bridge. The auggie image installs the pinned
`@augmentcode/auggie` from npm and runs `auggie --acp`; its license prohibits
redistribution, so it is also built locally only. COA's unmentioned owner-office messages come from a `rules.toml`
subscription rendered into its bundle, not a source patch.

## Antigravity CLI (`agy`) setup

Google Antigravity CLI (`agy`) is proprietary software, so no `agy` runtime
image is pushed to public GHCR. Starting in **0.9.2**, the published `hermes`
manager image supports `agy`, so you only need to build the `agy` harness image
locally on your Linux x86-64 host (reusing the published Buzz image—no local
Rust build needed):

```sh
rm -rf .image-build && python packaging/prepare_images.py
BUZZ=$(python -c "import json; print(json.load(open('src/team_builder/resources/images.json'))['buzz'])")
REV=$(git rev-parse HEAD)
docker build -f packaging/Dockerfile.harness \
  --build-arg HARNESS=agy --build-arg BUZZ_IMAGE="$BUZZ" --build-arg SOURCE_REVISION="$REV" \
  -t team-builder-agy:local .image-build/harness
```

Upgrade an existing installation to the 0.9.2+ wheel and register the local
`agy` image (or pass `--agy-image team-builder-agy:local --pull-harnesses agy`
to `team-builder init` on a fresh setup):

```sh
team-builder upgrade --manager-only
team-builder upgrade --harness agy --image team-builder-agy:local
```

Ask COA to create an agent on the `agy` harness (default model
`gemini-4-neon-high`, or specify any model ID from `agy models`), then complete
the one-time Google OAuth sign-in inside the agent's container:

```sh
docker exec -it <project>-agent-<id> team-builder-worker agy-login
```

The login helper runs `agy login --no-browser` with file-backed token storage
(`AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`) and any configured agent HTTP proxy,
persists OAuth refresh credentials under `/home/agent/.gemini`, and restarts the
agent's gateway automatically. Check or clear sign-in state later with
`docker exec <project>-agent-<id> agy login --status` or
`docker exec <project>-agent-<id> agy logout`. Full operator walkthrough:
[docs/agy-agent-guide.md](../docs/agy-agent-guide.md).

## Auggie setup

No published image supports auggie: v0.8.18 runtime images do not know the
harness, and the Auggie CLI license forbids redistributing an auggie image. Build
both the Team Builder runtime and the auggie harness image locally from this
checkout, and never push either to a public registry. The published Buzz image
can serve as `BUZZ_IMAGE`, so no local Rust build is needed:

```sh
python packaging/prepare_images.py
BUZZ=ghcr.io/tengso/triflection-team-builder/buzz@sha256:0fe89a77237791717e73f330365a00cd4b057b88ffb3b37765c1bf84102f9f3c
REV=$(git rev-parse HEAD)
docker build -f packaging/Dockerfile.hermes \
  --build-arg BUZZ_IMAGE=$BUZZ --build-arg SOURCE_REVISION=$REV \
  -t team-builder-hermes:local .image-build/hermes
docker build -f packaging/Dockerfile.harness \
  --build-arg HARNESS=auggie --build-arg BUZZ_IMAGE=$BUZZ --build-arg SOURCE_REVISION=$REV \
  -t team-builder-auggie:local .image-build/harness
```

`BUZZ` is the `buzz` entry in `src/team_builder/resources/images.json`. Install
the runtime, then the harness image:

```sh
team-builder upgrade --runtime-image team-builder-hermes:local
team-builder upgrade --harness auggie --image team-builder-auggie:local
```

Add `--manager-only` to the first command to update only the manager and keep
existing worker containers. Rebuild and repeat both steps after changing the
Team Builder source; the manager recreates running auggie agents from the new
harness image as it starts. `team-builder agent restart` keeps the old image,
and agents that are not running must be started through COA.

auggie agents sign in with an Augment session, not the shared provider key. On a
machine with a browser:

```sh
auggie auth login
# Keep only the session JSON; the command also prints usage text around it.
auggie token print | sed -n "s/^SESSION='\(.*\)'\$/\1/p" > augment-session.json
python3 -m json.tool augment-session.json > /dev/null && echo OK    # must print OK
```

Copy the file to the installation host, store it, and delete the copy:

```sh
team-builder credential augment-account --key-file augment-session.json
rm augment-session.json
```

Then ask COA for an auggie agent with `harness_credential augment-account`. The
session reaches the agent as `AUGMENT_SESSION_AUTH` and never appears in chat or
the dashboard. Agent models are Augment model IDs from `auggie model list --json`
(for example `claude-opus-5-5`, the default when no model is set). When the
session expires the agent's turns fail authentication; store a fresh session
under a new credential name, because existing credential IDs cannot be
overwritten, then switch the agent to it with
`team-builder harness-credential AGENT --credential NAME` or by asking COA.

## MinIO dependency mirrors

v0.6.0 pins unmodified Linux amd64 MinIO and mc images mirrored into the existing
public `buzz` package under `dependency-minio-0.6.0` and `dependency-mc-0.6.0`. These
tags contain dependencies, not the Buzz runtime. Fresh-install validation found
the previous Quay references unavailable to anonymous pulls. Existing installations
retain their infrastructure image pins.

- MinIO: `RELEASE.2025-09-07T16-13-09Z`, recovered from original
  `quay.io/minio/minio@sha256:14cea493d9a34af32f524e538b8346cf79f3321eff8e708c1e2960462bd8936e`.
- mc: `RELEASE.2025-08-13T08-35-41Z`, recovered from original
  `quay.io/minio/mc@sha256:a7fe349ef4bd8521fb8497f55c6042871b2ae640607cf99d9bede5e9bdf11727`.

The release includes the cached upstream image archive and matching upstream source
archives. Image configurations, filesystem layers and license notices are retained;
the mirror contains no installation data or credentials. The recovery workflow
checks the archive checksum before loading it and uses repository-scoped package
credentials. Its temporary archive URL conveys read access only.
