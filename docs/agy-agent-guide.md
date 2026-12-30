# Setting Up Antigravity CLI (`agy`) Agents — User's Guide

This guide walks through building, installing, signing in, configuring, and
operating Google Antigravity CLI (`agy`) worker agents in Buzz Team Builder.

New to Team Builder concepts (Buzz, Owner key, Chief of Agents, proposals, and
Mission Control)? Read the main [User's Guide](user-guide.md) first.

---

## 1. How `agy` Agents Work in Team Builder

Every `agy` agent runs inside its own isolated Linux Docker container (`UID 10000`,
read-only root filesystem, all Linux capabilities dropped, no Docker socket, 2 GiB
memory limit, 256-PID limit) and connects to your Buzz community through the
upstream `buzz-acp` gateway:

```text
Buzz Relay  <──WebSocket──>  buzz-acp  <──stdio JSON-RPC──>  team-builder-worker agy-acp  <──stdio──>  agy acp
```

Key design details:

- **Google OAuth authentication (no shared provider key exposure):** `agy`
  authenticates directly with Google OAuth (`oauth-personal`) inside the agent's
  persistent `/home/agent/.gemini` volume. The team's shared OpenRouter/OpenAI
  provider key is **never** injected into `agy` containers.
- **Per-session model & full `SOUL.md` prompt bridge:** `agy acp` initializes new
  ACP sessions to the account tier's default model. Team Builder's lightweight
  stdio bridge (`team-builder-worker agy-acp`) automatically applies the agent's
  configured model via ACP `session/set_model` (defaulting to
  **`gemini-4-neon-high`**) and injects the full managed `SOUL.md` instructions
  via `_meta.antigravity.systemPrompt.append` (avoiding Antigravity's 24 KB
  per-rule-file cap).
- **Container boundary instead of nested `bwrap`:** Team Builder configures
  `"toolPermission": "always-proceed"` and `--dangerously-skip-permissions` inside
  the container so `agy` does not attempt nested Bubblewrap (`bwrap --unshare-net`)
  sandboxing under `CapDrop: ALL`, allowing `buzz messages send`, `buzz media get`,
  `git`, and detached app servers to work unattended.
- **Full feature parity:** `agy` agents support managed skills
  (`~/.gemini/config/skills`), catalog MCP servers over Streamable HTTP with
  per-server `enabledTools` allowlists (`~/.gemini/config/mcp_config.json`),
  application release/deployment roles (`deployment_mcp.py` over stdio), scoped
  GitHub credentials, HTTP egress proxies, and operator-pinned `team-owner` DMs.
- **Local-only image build:** Because `agy` is proprietary Google software, no
  pre-built `agy` container image is published to public GHCR. You build
  `team-builder-agy:local` once on your Linux host from pinned, SHA-512-verified
  sources.

---

## 2. Prerequisites

1. **Linux `x86-64` (`amd64`) host** with **Docker Engine** and **Docker Compose v2+**.
   (`agy` requires a `glibc`-based Linux userland; the Team Builder harness image
   uses pinned Ubuntu).
2. **Python 3.12+** with `venv` and `pip` on the Linux host.
3. **A Buzz owner Nostr private key** and **a shared model provider key**
   (OpenRouter, OpenAI, or custom OpenAI-compatible endpoint) for **Chief of
   Agents (COA)**, which always runs on Hermes.
4. **A Google Account for `agy` sign-in** (personal Google Account, Google
   Workspace with **Team Standard** / **Team Premium** or **Workspace
   Pay-As-You-Go**, or **Gemini Enterprise**):
   - **Model eligibility note:** The default model `gemini-4-neon-high` (*Gemini
     4 Neon (High)*) requires a paid **Google AI Pro**, **Google AI Ultra**,
     **Team Standard / Team Premium**, **Pay-As-You-Go**, or **Gemini Enterprise**
     plan. If signing in with a **Free** or unlicensed Starter account, specify
     `gemini-helium-high` (or `gemini-4-hydrogen-high`) as the agent's model when
     creating or configuring it.

---

## 3. Build the Local `agy` Harness Image

Run the commands below on your Linux `x86-64` host. Release **0.9.2+** publishes
an updated manager/Hermes runtime image in GHCR that already understands the
`agy` harness, so you only need to build the `agy` worker image
(`team-builder-agy:local`) locally—reusing the published `buzz` image from
`src/team_builder/resources/images.json` (no Rust build needed):

```sh
git clone https://github.com/tengso/triflection-team-builder.git
cd triflection-team-builder
python3 -m venv .venv
. .venv/bin/activate
pip install 'https://github.com/tengso/triflection-team-builder/releases/download/v0.9.3/buzz_team_builder-0.9.3-py3-none-any.whl'

# Assemble clean source-only Docker build contexts (.image-build/ must not exist yet)
rm -rf .image-build && python packaging/prepare_images.py

BUZZ=$(python -c "import json; print(json.load(open('src/team_builder/resources/images.json'))['buzz'])")
REV=$(git rev-parse HEAD)

# Build the Antigravity CLI (agy) worker harness image (verifies SHA-512 of pinned agy archive)
docker build -f packaging/Dockerfile.harness \
  --build-arg HARNESS=agy \
  --build-arg BUZZ_IMAGE="$BUZZ" \
  --build-arg SOURCE_REVISION="$REV" \
  -t team-builder-agy:local .image-build/harness
```

*(Developing unreleased local source edits? Also run `pip install -e .` and
`docker build -f packaging/Dockerfile.hermes --build-arg BUZZ_IMAGE="$BUZZ" --build-arg SOURCE_REVISION="$REV" -t team-builder-hermes:local .image-build/hermes`,
then pass `--runtime-image team-builder-hermes:local` to `init` or `upgrade`.)*

*(Optional)* Verify the `agy` image offline without network access, secrets, or
model calls:

```sh
docker run --rm -i --network none --read-only \
  --tmpfs /home/agent:uid=10000,gid=10000 \
  --tmpfs /tmp \
  --tmpfs /work:uid=10000,gid=10000 \
  --cap-drop ALL \
  --entrypoint timeout team-builder-agy:local \
  90 python - < tests/integration/agy_smoke.py
```

Expected output: `PASS: Antigravity ACP initialization, OAuth gate and shutdown`.

---

## 4. Install or Upgrade Your Team

Choose **4.1** for a brand-new installation or **4.2** for an existing Team
Builder community.

### 4.1 Fresh installation

Initialize the community using the published 0.9.3 runtime and your local `agy`
harness image. Passing `--pull-harnesses agy` verifies the local
`team-builder-agy:local` image labels up front and pins its immutable
`sha256:…` image ID in `config.json`:

```sh
team-builder init \
  --bind 0.0.0.0 \
  --port 3100 \
  --agy-image team-builder-agy:local \
  --pull-harnesses agy \
  --dashboard
```

*(For an SSH-tunneled workstation setup, use `--advertised-url http://127.0.0.1:3400 --internal-url http://relay:3000 --bind 127.0.0.1 --port 3100` instead.)*

### 4.2 Existing installation (zero downtime for existing workers)

If you already run an older Team Builder installation:

```sh
# Inside your installation's active virtual environment:
pip install --upgrade 'https://github.com/tengso/triflection-team-builder/releases/download/v0.9.3/buzz_team_builder-0.9.3-py3-none-any.whl'

# 1. Update only the manager service to 0.9.3; COA, existing workers, and detached apps keep running
team-builder upgrade --manager-only

# 2. Register the local agy image digest and reload the manager
team-builder upgrade --harness agy --image team-builder-agy:local
```

> **Note:** Add `--state-dir /path/to/state` (or export `TEAM_BUILDER_STATE_DIR`)
> if your community does not use the default `~/.local/state/team-builder/default`.

---

## 5. Create an `agy` Agent and Sign In with Google OAuth

### Step 1 — Ask COA to create the agent

Connect your Buzz client to the community, open **Office Of COA**, and ask COA for
an agent on the `agy` harness:

> Create a private channel "Engineering" and an agent "Ada" in it on the agy
> harness. Ada builds and reviews backend services in Python and Go.

- **Default model:** Omit a model name to use **`gemini-4-neon-high`**.
- **Explicit model:** Name any Antigravity model ID, for example:
  > Create "Scout" in Engineering on the agy harness using model
  > gemini-helium-high.
- **Do not pass `harness_credential`:** `agy` agents sign in with Google OAuth in
  Step 2 and reject `harness_credential`.

Reply **`approve`** directly to COA's proposal message. COA provisions the agent
identity, registers it in the channel, and starts the worker container.

### Step 2 — Complete one-time Google OAuth sign-in on the host

Check the agent list to find the agent's container name (`<project>-agent-<id>`,
for example `tb-a1b2c3d4e5f6-agent-ada`):

```sh
team-builder agent list
```

The container will already show `Up (healthy)` because `agy acp` completes the
ACP `initialize` handshake and connects `buzz-acp` to the Buzz relay while
waiting for OAuth sign-in.

Run the built-in OAuth login helper inside the container:

```sh
docker exec -it <project>-agent-ada team-builder-worker agy-login
```

What happens:

1. The helper loads any configured agent HTTP proxy (`HTTP_PROXY` / `HTTPS_PROXY`)
   and forces file-backed token storage (`AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`),
   then runs `agy login --no-browser`.
2. Open the printed Google authorization URL in a browser on your laptop or phone
   and sign in with the Google / Google Workspace account for this agent.
3. Paste the authorization code back into the terminal prompt.
4. On success, OAuth refresh credentials are saved under the agent's persistent
   `/home/agent/.gemini` directory (`STATE/agents/ada/home/.gemini` on the host),
   and the helper prints:
   `Google OAuth sign-in saved; restarting agent gateway.`

Verify authentication status at any time:

```sh
docker exec <project>-agent-ada agy login --status
```

Exit code `0` confirms the agent is signed in. Access tokens refresh automatically
ahead of their 1-hour expiry across long turns, gateway restarts, and host
reboots.

### Step 3 — Talk to the agent in Buzz

Open `#Engineering` in Buzz and mention the agent:

> @Ada confirm you are online and list the tools and workspace path you have.

Ada runs a turn in `/work` and posts a threaded reply via `buzz messages send`.

---

## 6. Configuring Models, Skills, MCP, Deployments & DMs

### 6.1 Choosing or changing the model

To list every model ID currently available to the signed-in Google account:

```sh
docker exec <project>-agent-ada agy models
```

Common Antigravity model IDs include:

- `gemini-4-neon-high`, `gemini-4-neon-xhigh`, `gemini-4-neon-medium`, `gemini-4-neon-low` *(default: `gemini-4-neon-high`)*
- `gemini-4-carbon-high`, `gemini-4-carbon-medium`, `gemini-4-carbon-low`
- `gemini-helium-high`, `gemini-helium-xhigh`, `gemini-helium-medium`, `gemini-helium-low` *(available on all plans, including Free)*
- `gemini-4-hydrogen-high`, `gemini-4-hydrogen-xhigh`, `gemini-4-hydrogen-medium`, `gemini-4-hydrogen-low`
- `gemini-4-argon-high`, `gemini-4-argon-medium`, `gemini-4-argon-low` *(Gemini Enterprise)*
- `gemini-3.8-flash-high`, `gemini-3.8-flash-medium`, `gemini-3.8-flash-low`

Change an existing `agy` agent's model either in **Mission Control → Agents →
Ada → Configure → Model → Save and apply**, or by asking COA:

> Switch Ada to model gemini-4-carbon-high.

Only the agent's gateway restarts; detached background processes in `/work` and
its Google OAuth login are preserved.

### 6.2 Managed skills & `SOUL.md` personality

- **Skills** added in **Mission Control → Configure → Approved skills and MCP
  catalog** and assigned to an `agy` agent are installed automatically at
  `~/.gemini/config/skills/team-managed-<id>/SKILL.md` with YAML frontmatter.
  `agy` uses progressive disclosure (injecting skill names and descriptions first
  and loading full `SKILL.md` content on demand). Unassigning a skill removes its
  `team-managed-*` file while preserving any skills created inside `/work`.
- **Instructions and `SOUL.md`** are combined with Buzz delivery, attachment,
  GitHub, and release rules and injected directly into `agy acp` via
  `_meta.antigravity.systemPrompt.append` on every session—so prompts larger than
  24 KB are not truncated, and cloned repositories' own `/work/.../AGENTS.md`
  files are never overwritten.

### 6.3 Catalog MCP connections (`mcp_config.json`)

`agy` agents support remote catalog MCP servers written to
`~/.gemini/config/mcp_config.json` (permissions `0600`):

1. If the remote MCP server uses bearer authentication, store the secret on the
   host first:
   ```sh
   team-builder credential internal-docs-token --key-file ~/docs-mcp.token
   ```
2. In **Mission Control → Agents → Ada → Configure → Approved skills and MCP
   catalog**, add an **MCP connection** entry with:
   - **MCP HTTP(S) endpoint:** Must be a **Streamable HTTP** endpoint (MCP spec
     `2025-03-26`, typically ending in `/mcp`). `agy` does not support legacy
     `2024-11-05` HTTP+SSE (`/sse`) endpoints.
   - **Named credential:** `internal-docs-token` (resolved privately into an
     `Authorization: Bearer …` header in `mcp_config.json`; never shown in chat or
     the dashboard).
   - **Allowed MCP tool names:** Explicit comma-separated tool allowlist. Team
     Builder maps non-empty lists to `enabledTools` in `mcp_config.json`; an
     empty list (`empty means none`) writes `"disabled": true` so no tools from
     that endpoint are exposed.
3. Check the MCP entry under **MCP connections** (or ask COA to assign the catalog
   ID via `configure_agent`) and apply. Revoking all MCP assignments resets
   `mcp_config.json` to `{"mcpServers": {}}`.

### 6.4 Application release & deployment roles (`deployment_mcp.py`)

`agy` agents can act as UAT (`staging`) or `production` release agents on par with
Hermes, Codex, and Devin:

- Ask COA in **Office Of COA** (or use `team-builder deployment grant` on the
  host):
  > Make Ada a release agent and grant Ada staging deployment access for
  > my-webapp.
- Team Builder automatically:
  1. Mounts `/run/team/deployment_mcp.py` (read-only) and registers the local
     `stdio` `deployments` MCP server in `~/.gemini/config/mcp_config.json` with a
     scoped `DEPLOYMENT_TOKEN`.
  2. Installs the `team-managed-team-release-runbook` skill under
     `~/.gemini/config/skills/`.
  3. Renders `/run/team/rules.toml` so `buzz-acp` wakes Ada when the human owner
     replies `approve` to a frozen deployment or configuration proposal in Ada's
     channel.

See the [Application Deployment Guide](application-deployment-guide.md) for the
full UAT-to-production release workflow.

### 6.5 GitHub access

Provision a fine-grained GitHub PAT on the host and grant it to the `agy` agent:

```sh
team-builder github-credential github-eng --key-file ~/gh-pat.txt
team-builder github-access ada --credential github-eng
```

(Or ask COA: *"Assign GitHub credential github-eng to Ada."*) HTTPS `git clone`,
`fetch`, and `push` authenticate automatically via a `https://github.com`-only
credential helper, and API scripts can read `$GITHUB_TOKEN_FILE`.

### 6.6 Scoped team-owner direct messages

By default, worker agents answer mentions in channels and DMs from their
registered owner (COA). On v0.9.1+, the operator can opt a non-release `agy`
agent into direct 1:1 DMs from the human team owner without expanding control
commands:

```sh
STATE="${TEAM_BUILDER_STATE_DIR:-$HOME/.local/state/team-builder/default}"
python -m team_builder.dm_policy "$STATE" team-owner ada
docker compose -f "$STATE/compose.yaml" restart manager
docker compose -f "$STATE/compose.yaml" up -d --no-deps --wait manager
```

> **Note:** Community-wide DMs (`community`) remain restricted to eligible Hermes
> agents, and release/deployment agents are ineligible for additional DM grants on
> any harness. Revoke at any time with `owner-only` instead of `team-owner`.

### 6.7 Live progress, status cards, and native Buzz observer streaming

Long-running engineering tasks (such as PR implementation, PR reviews, or full
integration test suites) automatically surface live progress across three
channels—**enabled by default across all Team Builder harnesses** (`hermes`, `pi`,
`codex`, `opencode`, `devin`, and `agy`):

1. **Automatic NIP-38 profile status & live-edited thread progress card:**
   - Every harness runs behind Team Builder's shared ACP progress sidecar
     (`team_builder.acp_progress`). When a turn runs past ~10 seconds (or as soon
     as the agent emits a multi-step ACP plan such as `update_steps` or `todo`),
     the sidecar updates the agent's NIP-38 Buzz profile status
     (`buzz users set-status`) with the active step, current tool summary, and
     elapsed timer, and clears it automatically when the turn ends.
   - When an active tool/plan turn runs past ~25 seconds without an immediate
     reply, the sidecar posts **one** progress card into the active thread and
     updates that **same** message in place (`buzz messages edit`) every ~20
     seconds—finalizing it to a compact `✅ Work log` on completion (set
     `TEAM_BUILDER_PROGRESS=0` to disable).
   - Worker gateways run `buzz-acp` with `--idle-timeout 5400` (90 minutes,
     strictly under the 2-hour `--max-turn-duration 7200`) so 25+ minute
     background test commands are not prematurely cancelled.
2. **Mission Control activity telemetry:**
   - Mission Control (**Overview** and **Activity**) displays live `Active tasks`
     counts and sanitized `acp::tool` activity entries in real time.
3. **Native Buzz Desktop & Mobile live ACP Observer stream (`--relay-observer`):**
   - Buzz Desktop and Buzz Mobile include a native NIP-44-encrypted live ACP
     observer drawer (`kind: 24200`) and verify direct human-owner NIP-OA
     signatures plus `kind: 10100` runtime status records (`"online"` /
     `"offline"`).
   - On `team-builder init`, Team Builder pre-attests **COA** plus a pool of 16
     future worker identities while your owner key is in memory once (never
     saving your owner private key to disk). Newly created agents across all
     harnesses automatically draw from this pre-attested pool, materialize
     `users.agent_owner_pubkey` on the relay, and enable `--relay-observer` by
     default.
   - On existing installations (or once all 16 pre-attested slots have been used),
     attest existing workers and replenish the pool with one host command:
     ```sh
     team-builder agent attest --all
     # Or attest a single agent / replenish N future slots:
     team-builder agent attest ada
     team-builder agent attest --pool 16
     ```

---

## 7. Day-2 Operations

### Switch or re-authenticate a Google account in place

Unlike credential-pinned harnesses, switching an `agy` agent to a different Google
account does **not** require archiving or recreating the agent:

```sh
docker exec -it <project>-agent-ada agy logout
docker exec -it <project>-agent-ada team-builder-worker agy-login
```

The agent keeps its Buzz identity, channel memberships, `/work` files, and
configuration revisions.

### HTTP forward proxy

If your Linux host requires an outbound HTTP proxy:

```sh
team-builder proxy set --url http://proxy.corp.internal:3128
```

Both the running `agy acp` gateway and `team-builder-worker agy-login` inherit
`HTTP_PROXY`, `HTTPS_PROXY`, and `NO_PROXY` automatically.

### Backups and security

`team-builder backup` archives `STATE/agents/<id>/home`, which includes the
`agy` agent's file-backed Google OAuth refresh token and SQLite conversation
databases under `.gemini/`. Store backup archives encrypted and private (`0600`),
just as you do for `secrets.json` and `credentials/`.

### Upgrading the `agy` CLI version

1. Update the `"agy"` `version`, `url`, and `sha512` fields in
   `packaging/sources.json` (values come from
   `https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_amd64.json`).
2. Rebuild `team-builder-agy:local` ([Section 3](#3-build-the-local-agy-harness-image)).
3. Run:
   ```sh
   team-builder upgrade --harness agy --image team-builder-agy:local
   ```
   The manager records the new image digest and recreates running `agy` containers
   while preserving `/home/agent` (including your Google OAuth sign-in) and
   `/work`. (`team-builder agent restart` restarts only the container/gateway on
   the *existing* image and does not switch images.)

---

## 8. Troubleshooting

Useful diagnostic commands on the Linux host:

```sh
team-builder agent list                              # container status, health, and image
docker exec <project>-agent-ada agy login --status   # verify Google OAuth sign-in (0 = signed in)
docker exec <project>-agent-ada agy models           # list models eligible for the signed-in account
docker exec <project>-agent-ada agy mcp list         # inspect loaded stdio and HTTP MCP servers
team-builder logs ada --tail 200                     # buzz-acp and agy acp gateway output
team-builder doctor                                  # read-only installation health check
```

| Symptom | Cause | Fix |
| --- | --- | --- |
| `agy runtime image is not installed; run team-builder upgrade --harness agy --image IMAGE` | Installation `config.json` has no `agy` image recorded yet. | Build `team-builder-agy:local` ([Section 3](#3-build-the-local-agy-harness-image)) and run `team-builder upgrade --harness agy --image team-builder-agy:local`. |
| COA rejects `create_agent` with `Input should be 'hermes', 'pi', 'codex', 'devin' or 'opencode'` | The running `manager` container still uses a pre-0.9.2 runtime image. | Install the 0.9.2+ wheel and run `team-builder upgrade --manager-only` (or pass `--runtime-image team-builder-hermes:local` for a local source checkout). |
| Container is `Up (healthy)`, but mentions fail with `Authentication required` (`-32000`) | Google OAuth sign-in has not been run yet (or was signed out). | Run `docker exec -it <project>-agent-<id> team-builder-worker agy-login`. |
| Turn fails with model unavailable / ineligible for account or license | Default `gemini-4-neon-high` is not included on Free or unlicensed Starter accounts. | Run `docker exec <project>-agent-<id> agy models` to check eligible models, then switch the agent to `gemini-helium-high` (or `gemini-4-hydrogen-high`) in Mission Control or via COA. |
| Catalog MCP server fails to connect on `agy` while working on another client | Endpoint speaks legacy MCP `2024-11-05` HTTP+SSE (`/sse`). | Point the catalog entry at the server's **Streamable HTTP** endpoint (typically `/mcp`), which `agy` requires. |
| Catalog MCP server appears as `disabled` in `agy mcp list` | Its catalog entry has an empty **Allowed MCP tool names** list. | By design in Team Builder, an empty tool allowlist means *no tools allowed*. Create a new catalog entry ID listing the specific tool names to expose. |
| `agy login --no-browser` fails to reach Google on a proxied host | `agy login` was invoked directly via `docker exec` without loading `/run/team/env.json`. | Use `docker exec -it <project>-agent-<id> team-builder-worker agy-login`, which loads the managed `HTTP_PROXY` / `HTTPS_PROXY` settings automatically. |
