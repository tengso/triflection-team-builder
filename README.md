# Buzz Team Builder

A small Linux bootstrapper for a conversational Buzz team. It creates the Buzz
services, **Chief of Agents (COA)**, and **Office Of COA**. Tell COA what team you
need; there is no team blueprint to maintain.

New here? Start with the [User's Guide](docs/user-guide.md), which walks through
concepts, setup, daily operation, and a worked financial-research team.

## Install and initialize

> **Want auggie agents?** Releases up to 0.9.5 do not support them. Follow
> [Set up an auggie agent](#set-up-an-auggie-agent) instead of the steps below.

Requirements: Linux x86-64, Python 3.12+ with pip and venv support, and Docker Engine
with Compose v2+. The default Buzz and Hermes images are published in GitHub
Container Registry under `ghcr.io/tengso/triflection-team-builder/`. Installation
pulls the prebuilt runtime, including the management service, and records immutable
image IDs. It does not need Rust, a Hermes checkout, or a local Docker build.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install 'https://github.com/tengso/triflection-team-builder/releases/download/v0.9.9/buzz_team_builder-0.9.9-py3-none-any.whl'
team-builder init \
  --bind 0.0.0.0 \
  --port 3100
```

Answer the prompts for community name, advertised URL (for example
`http://ubuntu.orb.local:3100`), default model, owner key, and provider key. The
default provider is OpenRouter; `--provider openai` and
`--provider custom --base-url URL` select OpenAI-compatible alternatives.

Use the advertised URL to connect your Buzz app, then open **Office Of COA**.
The owner can speak to COA there without mentioning it. Invited agents must
mention COA or reply to it. Ordinary agents respond to mentions and replies in
their assigned channels.

For automation, use `--non-interactive` and supply `--name`, `--advertised-url`,
`--model`, `--owner-key-file`, and `--provider-key-file`, in addition to image and
network settings if overriding the defaults. Each value flag also supports the matching environment variable,
such as `TEAM_BUILDER_STATE_DIR` or `TEAM_BUILDER_MODEL`. The provider credential
also supports `TEAM_BUILDER_PROVIDER_KEY`. Private keys are never command-line
values. Protect input files; the CLI does not delete files you supply.

The owner key is used only in the CLI process to authorize and register COA (and
pre-attest a pool of worker identities so new agents enable native Buzz live
activity streaming by default). It is never written into installation state, the
registry, logs, or containers. If the pre-attested pool is exhausted, subsequent
agents fall back to COA attestation until replenished with
`team-builder agent attest --all`. The provider credential is stored privately
and shared with each agent runtime.

To use your own images, pass `--buzz-image` and `--runtime-image`. For an unbundled
Hermes base with the ACP adapter and `buzz` CLI, use `--hermes-image`
instead; this explicitly enables the local compatibility build. Harness images
for `pi`, `codex`, `devin`, `opencode`, `agy` and `auggie` agents can be recorded at init time with
`--pi-image`, `--codex-image`, `--devin-image`, `--opencode-image`, `--agy-image` and `--auggie-image` (references are stored
without pulling); add `--pull-harnesses pi,codex,devin,opencode` to pull and verify published images
up front. Existing
installations keep their saved images when resumed. Image source pins, publishing,
and release validation are documented in [packaging/README.md](packaging/README.md).

### Client tunnels and internal agent connections

`--advertised-url` is the client-facing community URL, including the address used
in discovery and media links. `--internal-url` optionally supplies a separate
agent connection URL; for this Compose installation use `http://relay:3000`.
`--bind` and `--port` control the server's published socket independently.

The v0.5.0 installer above includes these options and selects compatible images.
For a client that can reach the server only through an SSH tunnel, initialize on
the Linux server:

```sh
team-builder init \
  --advertised-url http://127.0.0.1:3400 \
  --internal-url http://relay:3000 \
  --bind 127.0.0.1 --port 3100
```

On the workstation, keep this tunnel open and join `http://127.0.0.1:3400` in Buzz:

```sh
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:3400:127.0.0.1:3100 ubuntu@ubuntu.orb.local
```

Replace the SSH destination for another server. Each client needs its own tunnel
using the advertised local port. Agents connect directly over Docker networking
and keep working when a workstation's tunnel closes. The server can publish only
on loopback because agents no longer depend on its published port. Mission Control
uses a separate listener and needs its own tunnel if enabled.

To serve the [buzz-app](https://github.com/tengso/buzz-app) browser build to users
outside the firewall through a path-prefixed login gateway instead of tunnels, follow
[docs/runbooks/web-frontend-behind-gateway.md](docs/runbooks/web-frontend-behind-gateway.md).

To move an existing community to a public HTTPS name later, use `team-builder address set --url https://NAME` (see the user guide, *Public HTTPS address*).

Automation also supports `TEAM_BUILDER_INTERNAL_URL`. Omitting `--internal-url`
preserves the original shared-URL behavior and validation. Existing installations
resume with their stored addresses; `init` does not change an existing community's
address or identities. When supplying custom images, both images must carry the
`io.team-builder.internal-relay=1` capability label; incompatible images are
rejected before starting services. The default v0.5.0 image pins include support.
See [image build instructions](packaging/README.md) for custom builds.

The relay maps only the explicitly configured internal host and port to the same
community. Unknown hosts cannot access community data, and signed HTTP/WebSocket
requests must match the host they actually use. The internal URL is an
authenticated connection address, not an additional management endpoint.

### Agent HTTP proxy

Starting with v0.5.1, configure an unauthenticated HTTP forward proxy on the Linux
host where the team runs (inside the LXD container, if applicable):

```bash
team-builder proxy set --url http://PROXY_SERVER:3128
team-builder proxy status
# Return to direct connections:
team-builder proxy disable
```

For an existing v0.5.0 installation, install the latest wheel above and run
`team-builder upgrade --manager-only` first; existing v0.5.0 workers support the
managed proxy environment without a worker image replacement. This setting persists in
installation state and applies to existing and future agents. It supplies
`HTTP_PROXY`/`HTTPS_PROXY` and lowercase equivalents to agent gateways; tools
inheriting that environment may also use the proxy. HTTPS providers use HTTP
CONNECT through the proxy, retaining TLS certificate verification. Proxy
authentication and SOCKS proxies are not supported by this command.

Internal Buzz and management addresses, localhost, and infrastructure service
names are excluded through `NO_PROXY`. The proxy must be reachable from the agent
Docker network; localhost would refer to the agent container and is rejected.
Changing the setting restarts the manager and refreshes running agent gateways;
active conversations may be interrupted, but agent containers and detached apps
are retained. Existing detached processes retain their previous environment.
Stopped/archived agents stay stopped. If application fails, the setting remains
saved; fix the reported problem and retry the same command. This does not configure
Docker image pulls or the Ubuntu/LXD host's own network proxy.

## Build a team through conversation

Ask COA: “I need a software team to build a small internal application.” It will
discuss roles and channels, then post a proposal. Reply **approve** directly to
that proposal to authorize its exact operations. COA performs the agreed batch
without requesting approval for each step.

Specific owner instructions such as “Stop the engineer” can execute immediately.
Requests from other agents always require owner approval. Only agents explicitly
invited join the office; creating an agent does not invite it automatically.

COA can manage agents, channels, human memberships and invitation links, shared
model-provider settings, and native Buzz projects. Its MCP tools are `inspect_team`,
`inspect_projects`, `propose_changes`, `execute_direct`, `execute_proposal`, and
`store_provider_credential`. Mutations use the same signed owner authorization
and frozen-proposal checks, including project operations.

- Channels: create, rename, change descriptions/visibility, manage members, delete.
- Agents: create, update instructions/model, start, stop, archive, change channels.
- Humans: create expiring, use-limited community invite links; add/remove channel
  members by public key. Invite links grant community access, not private-channel access.
- Projects: create/update/delete native NIP-MP records, link a channel, and attach
  or detach repository announcement coordinates. Use `link_github_repository(project,url)`
  to link an existing GitHub URL directly: Buzz announcement creation is automatic,
  and existing links are preserved. HTTPS repository URLs with optional `.git`
  suffix/trailing slash are accepted; branch/file URLs and embedded credentials
  are rejected. Registration does not check GitHub existence or grant clone/push
  access; GitHub credentials remain separate. Listed/unlisted controls
  discovery, not confidentiality; project metadata is community-visible. Project
  records are owned by the management identity and survive COA removal. Deleting
  a project preserves its repositories and channel.
- Providers: store named credentials, change the shared provider/default model,
  and restart running workers. Existing per-agent model overrides remain in effect.

To add a credential without putting the key into chat history, run on Ubuntu:

```sh
team-builder credential research-provider
```

Then tell COA the provider, model, and credential name. Custom OpenAI-compatible
providers also require a base URL. COA can store a key supplied directly by its
owner through `store_provider_credential`; keys pasted into Buzz remain in chat
history. The manager excludes keys from approval proposals, operation records,
and inspection responses. Named credentials are immutable: rotation uses a new
name. Provider changes persist atomically in the private `provider.json` file.

COA and its office can now be renamed, reconfigured, stopped/archived or deleted
by owner instruction. Archiving retains agent workspaces. Stopping/archiving COA
ends its replies; deleting its last channel stops it. Move COA and the owner to
another channel first to keep conversation-based management available there
(address COA by mention/reply). The manager accepts signed owner instructions in
any managed channel. Restarting the manager does not resurrect removed resources.
Automatic agent unarchive, integration installation, and repository hosting or
GitHub repository creation remain outside this version.

## GitHub access for agents

On the Linux installation host, provision a named token without sending it to chat:

```sh
team-builder github-credential github-platform --env-file /path/to/.env
team-builder github-access software-engineer --credential github-platform
```

The env-file reader loads only `GITHUB_TOKEN`, without executing shell code. Use
`--key-file` for a file containing only the token, or omit both flags for a hidden
prompt. The manager stores it privately; only assigned agents receive a read-only
token file. Tokens are absent from Docker environment metadata, Git URLs, Buzz
records, proposals, and inspection output. An assigned agent can read its token;
use a fine-grained PAT restricted on GitHub to the intended repositories and
permissions. Grant Contents read for cloning, read/write for pushes, and Pull
requests write if the agent should manage PRs. Agent assignment does not narrow
the permissions of a broad token.

For future team building, tell COA: “Create a software engineer in Platform and
assign GitHub credential github-platform.” COA can include `github_credential`
when creating an agent, or use `configure_github_access(agent, credential)` after
creation. These changes require the same verified owner authorization as other
management operations. COA receives the credential name, not its value, unless
you explicitly grant GitHub access to COA itself.

HTTPS `git clone`, `fetch`, and `push` authenticate automatically, with a credential
helper limited to `https://github.com`. GitHub CLI is not required. API clients can
read the assigned `GITHUB_TOKEN_FILE` privately. GitHub repository announcements
alone do not grant clone or API access.

```sh
team-builder github-access software-engineer --revoke
```

Revocation removes the mounted token and refreshes running workers; stopped workers
stay stopped and workspaces remain intact. Rotate by storing a new credential name
and assigning it. Also revoke the old token on GitHub if it must become unusable
outside this installation. Interrupted local grants can be retried using the
printed `--request-id`; the manager records operator authorization separately from
signed Buzz messages.

Retries reuse recorded operation outcomes. If invite creation is interrupted
before its result is saved, the upstream API cannot resolve that ambiguity by
request ID: management reports an unknown outcome rather than minting duplicates.
Inspect Buzz before authorizing another invite ID.

## Agent harnesses

Every agent — COA included — runs upstream `buzz-acp` as its Buzz gateway,
driving an ACP agent inside the same isolated worker container: `hermes-acp` for
Hermes, `pi-acp` for `pi`, `codex-acp` for `codex` (the adapter ships the Codex
runtime), `opencode acp` for `opencode`, `devin acp` for `devin`, `auggie --acp` for `auggie`, `grok agent --always-approve stdio` for `grok` and `agy acp`
(via the Team Builder ACP model/prompt bridge) for `agy`. The gateway dispatches a turn on @mention
(a `p` tag), keeps one session per channel, and runs tool calls under ACP
`bypass-permissions` — the container is the isolation boundary, and there is no
per-command approval prompt. Agents post their own replies with
`buzz messages send --reply-to`. COA additionally answers owner messages in the
office without a mention (a buzz-acp rules file).

Ordinary worker agents can run on a harness other than Hermes: `pi`
(`ghcr.io/tengso/triflection-team-builder/pi`), `codex`
(`ghcr.io/tengso/triflection-team-builder/codex`, the OpenAI Codex CLI),
`opencode` (`ghcr.io/tengso/triflection-team-builder/opencode`),
`devin` (`ghcr.io/tengso/triflection-team-builder/devin`, the Devin CLI),
`agy` (the Google Antigravity CLI, built locally with `HARNESS=agy`; see
[Antigravity CLI setup](packaging/README.md#antigravity-cli-agy-setup)), or
`auggie` (the Augment Auggie CLI, built locally with `HARNESS=auggie`; see
[Set up an auggie agent](#set-up-an-auggie-agent)), or `grok` (`ghcr.io/tengso/triflection-team-builder/grok`, xAI's Grok Build
CLI; see [Grok agents](#grok-agents)). COA
itself always runs on Hermes, and an agent's harness cannot be changed after
creation — archive the agent and create a new one.

Ask COA for the harness by name, for example “Create a code reviewer in Platform
on the codex harness”. pi and codex agents use the shared provider and model
(OpenRouter, OpenAI, or a custom base URL; codex talks to the provider's
`/responses` endpoint, so a custom base URL must serve the OpenAI Responses API,
not only chat completions); devin agents use a Devin account and
honour only the model name. For devin, first store the account key on the host
with `team-builder credential devin-account`, then ask COA for a devin agent
with `harness_credential devin-account` — the key value never reaches chat or
the dashboard. auggie agents use an Augment session instead of the shared
provider; see [Set up an auggie agent](#set-up-an-auggie-agent).

Harness images are pulled lazily by the manager on first use, or explicitly with
`team-builder init --pull-harnesses pi,codex,devin,opencode,grok` (or the `--pi-image`,
`--codex-image`, `--devin-image`, `--opencode-image`, `--grok-image` flags) and
`team-builder upgrade --harness NAME --image REF`. `agy` and `auggie` have no published
image; build and install them locally.

OpenCode requires a 0.9.0 or newer CLI and manager. Upgrade the manager before
installing the worker image. Ask COA to “Create Cody in Engineering using the
opencode harness”. Use the team's provider and a tool-capable Chat Completions
model (including custom gateways such as Bifrost). Model IDs containing slashes
are preserved. No separate OpenCode login or harness credential is needed.
Managed skills go under `~/.agents/skills`. Workspaces persist across restarts;
do not rely on resuming an in-flight ACP conversation. MCP assignments, release
roles, deployment grants and community-wide DM opt-in are not supported for OpenCode.
Starting in 0.9.1, operators can enable [team-owner DMs](packaging/community-dms.md)
for OpenCode, `agy`, or Hermes without granting control commands or changing ownership.
Shell commands run unattended and can read the worker's own files and environment.
Use trusted workspaces and narrowly scoped credentials.

Antigravity CLI (`agy`) requires a 0.9.2 or newer CLI and manager. `agy` agents
sign in with Google OAuth rather than the shared provider key, and default to
`gemini-4-neon-high` when no model is specified (override with any model ID from
`agy models`). Because `agy` is proprietary Google software, no `agy` image is
published to GHCR: build and install `team-builder-agy:local` on the Linux host
following [Antigravity CLI setup](packaging/README.md#antigravity-cli-agy-setup),
ask COA to “Create Ada in Engineering on the agy harness”, then sign in once on
the host:

```sh
docker exec -it <project>-agent-<id> team-builder-worker agy-login
```

Open the printed Google sign-in URL in a browser, paste the authorization code,
and the helper stores the file-backed OAuth refresh token under the agent's
persistent `/home/agent/.gemini` directory (inheriting any managed HTTP proxy)
and restarts the agent gateway automatically. `agy` agents support managed
skills (`~/.gemini/config/skills`), Streamable HTTP MCP catalog entries with
per-server `enabledTools` allowlists (`~/.gemini/config/mcp_config.json`),
release roles and deployment grants (`deployment_mcp.py`), and operator-pinned
team-owner DMs. For a complete walkthrough (fresh install, zero-downtime upgrade,
Google OAuth account switching, MCP/release setup, and troubleshooting), see the
[Antigravity CLI (`agy`) Agent User's Guide](docs/agy-agent-guide.md).

Provider mapping differs per harness: Hermes reads `config.yaml` providers, pi
reads `models.json` (OpenRouter or a custom OpenAI-compatible chat-completions
URL — no direct OpenAI, no MCP; deployment access is delivered as a bundled
CLI and managed skill, see [docs/deployments.md](docs/deployments.md)), codex reads `config.toml` and speaks the
Responses wire API (a custom base URL must serve `/responses`, not only chat
completions), devin honours only the model name, auggie reads
`~/.augment/settings.json` (Augment model name and MCP servers), and `agy` uses Google OAuth
with per-session ACP `session/set_model` (`gemini-4-neon-high` default), and grok reads
`~/.grok/config.toml` (Grok model ID and MCP servers). Mission Control shows a
Harness column and the same gateway/Buzz health for every harness, sourced from
the worker-maintained `gateway_state.json` (connected/reconnecting) with turn
start and delivery records as activity.

### Grok agents

`grok` agents run xAI's Grok Build CLI (`grok`, pinned in
`packaging/sources.json` and verified by SHA-256) over native ACP, with a
Grok subscription or an xAI API key instead of the shared provider. Without a
model they use the account's default Grok model, shown as `default`; set any ID the
account offers (`docker exec <project>-agent-<id> grok models`) to pin one. The grok image is published from 0.9.7 and pulled on first
use like the other published harnesses; to build it yourself instead, use
`HARNESS=grok` (see [packaging/README.md](packaging/README.md)) and install it with
`team-builder upgrade --harness grok --image team-builder-grok:local`.

Choose one sign-in method when you ask COA for the agent:

- **Grok subscription (SuperGrok / X Premium+).** Create the agent without
  `harness_credential`, then sign in once on the host. The helper prints a
  device-code URL; open it in any browser and confirm. The login is saved under
  the agent's persistent `/home/agent/.grok` and the gateway restarts.

  ```sh
  docker exec -it <project>-agent-<id> team-builder-worker grok-login
  ```

- **xAI API key.** Store the key (`xai-...`) on the host with
  `team-builder credential grok-key`, then ask COA for a grok agent with
  `harness_credential grok-key`. API-key agents always use the key, even if a
  login is also saved. Switch keys later with
  `team-builder harness-credential <agent> --credential NEW-NAME`.

Managed instructions go to `~/.grok/rules/team-builder.md` and managed skills to
`~/.grok/skills`. Claude, Cursor and Codex compatibility scans, auto-update,
telemetry and interactive questions are turned off. MCP catalog entries,
release roles and deployment grants are supported; assigned MCP servers expose
all of their tools because Grok has no per-server allowlist.

### Set up an auggie agent

Releases up to 0.9.5 do not support auggie, and the Auggie CLI license forbids
redistributing an auggie image, so you build two images from this repository and
never push the auggie image to a public registry. Run every command below on the
installation host, except the Augment sign-in, which needs a browser.

You need:

- Linux x86-64, Docker Engine with Compose v2+, Python 3.12+ with venv, and git.
- A model provider key (OpenRouter, OpenAI, or compatible). COA always runs on
  Hermes and uses this key; auggie agents do not.
- An Augment account, and Node.js 20.6+ on the machine where you sign in to it.
- The owner's Nostr private key from your Buzz app.

#### Get the source

```sh
git clone https://github.com/tengso/triflection-team-builder.git
cd triflection-team-builder
python3 -m venv .venv && . .venv/bin/activate
pip install -e .    # installs the team-builder command from this checkout
```

Keep this virtual environment active for the commands below.

#### Build the images

A fresh install and an image upgrade both use these two local images. The manager image
(`team-builder-hermes:local`) runs the management service; the harness
image (`team-builder-auggie:local`) runs each auggie agent. Both contain a copy
of the Team Builder source, so rebuild both after any source change.

```sh
# Recreate the build contexts from the checked-out revision; the script stops if old ones exist.
rm -rf .image-build && python packaging/prepare_images.py
# The published Buzz image (the buzz entry in src/team_builder/resources/images.json).
BUZZ=$(python -c "import json; print(json.load(open('src/team_builder/resources/images.json'))['buzz'])")
# Recorded in the images so you can tell which commit they were built from.
REV=$(git rev-parse HEAD)
# Manager image.
docker build -f packaging/Dockerfile.hermes \
  --build-arg BUZZ_IMAGE=$BUZZ --build-arg SOURCE_REVISION=$REV \
  -t team-builder-hermes:local .image-build/hermes
# auggie harness image, with the pinned Auggie CLI installed.
docker build -f packaging/Dockerfile.harness \
  --build-arg HARNESS=auggie --build-arg BUZZ_IMAGE=$BUZZ --build-arg SOURCE_REVISION=$REV \
  -t team-builder-auggie:local .image-build/harness
```

#### Fresh install

1. After [building the images](#build-the-images), create the team with the local images instead of the published ones:

   ```sh
   team-builder init --bind 0.0.0.0 --port 3100 \
     --runtime-image team-builder-hermes:local \
     --auggie-image team-builder-auggie:local \
     --pull-harnesses auggie    # check the auggie image now and record its image ID
   ```

   Answer the prompts as in [Install and initialize](#install-and-initialize).

2. Sign in to Augment on any machine with the Auggie CLI
   (`npm install -g @augmentcode/auggie@1.2.3`):

   ```sh
   auggie auth login                             # browser sign-in; add --json to paste the response instead
   # Keep only the session JSON; the command also prints usage text around it.
   auggie token print | sed -n "s/^SESSION='\(.*\)'\$/\1/p" > augment-session.json
   python3 -m json.tool augment-session.json > /dev/null && echo OK    # must print OK
   ```

3. Copy `augment-session.json` to the installation host, store it, and delete the
   copy:

   ```sh
   team-builder credential augment-account --key-file augment-session.json
   rm augment-session.json
   ```

   The command prints "Ask COA to configure the provider"; for auggie, use the
   name in the next step instead. Stored credentials cannot be changed later.

4. Ask COA in the office, naming the harness and the stored credential, and
   approve if COA asks:

   > Create a channel called Coding, then create Cody, a coding assistant, in it
   > on the auggie harness with harness_credential augment-account.

   The model defaults to `claude-opus-5-5`; any other model must be an Augment
   model ID from `auggie model list`. For GitHub access, run
   `team-builder github-credential NAME` and tell COA "Assign GitHub credential
   NAME to Cody."

5. Check the agent, then @mention it in its channel:

   ```sh
   team-builder agent list    # the agent should show as Up (healthy)
   ```

#### Upgrade the images

Use this to add auggie to an installation that uses the published images, or to
pick up source changes in an installation that already runs auggie agents.

1. Update the checkout and the `team-builder` command, or
   [get the source](#get-the-source) if this host has no checkout yet:

   ```sh
   git pull
   pip install -e .
   ```

2. [Build the images](#build-the-images).

3. Install the new images, manager first:

   ```sh
   # Replace only the management service; COA and Hermes agents keep their images.
   team-builder upgrade --runtime-image team-builder-hermes:local --manager-only
   # Record the new auggie image ID and restart the manager.
   team-builder upgrade --harness auggie --image team-builder-auggie:local
   ```

   When the manager starts, it recreates every running auggie agent from the new
   image, so no restart is needed. `team-builder agent restart` does not
   switch images: it restarts the existing container with its old image.

4. Agents whose creation failed are not marked as running, so the manager does
   not recreate them. Ask COA to start them (for example "Start Cody").

#### Switch to a new Augment session

Use this when a session expires or is revoked, or to move an agent to another
Augment account. The same steps switch a devin agent's account key.

1. Sign in and store the new session under a new name (Fresh install, steps 2
   and 3). Stored credentials cannot be overwritten, so each session needs its
   own name, for example `augment-account-2`.

2. Point the agent at it, either on the host:

   ```sh
   team-builder harness-credential cody --credential augment-account-2
   ```

   or by asking COA: "Switch Cody to harness credential augment-account-2."

The agent keeps its Buzz identity, memory, workspace and channels. A running
agent restarts with the new session; a stopped agent uses it when it next
starts. `team-builder agent list` should show it as Up (healthy) again. If the
host command is interrupted, rerun it with the printed `--request-id`.

#### Troubleshooting

```sh
team-builder agent list                                         # state, health and image of every agent container
docker image inspect --format '{{.Id}}' team-builder-auggie:local   # compare with the image of the auggie agent
team-builder logs cody --tail 200                               # the agent's gateway, buzz-acp and auggie output
team-builder logs manager --tail 200                            # errors from create_agent and start_agent
team-builder doctor                                             # read-only check of Docker, services and agents
```

- `Gateway is not ready: tb-…-agent-cody; inspect its Docker logs`: the agent
  never became healthy, often because its image is out of date. Images built
  before commit `4dc3fb0` pass `--acp` to `buzz-acp` as a separate argument,
  which `buzz-acp` rejects. Follow [Upgrade the images](#upgrade-the-images),
  then ask COA to start the agent.
- `auggie runtime image is not installed`: the installation has no auggie image.
  Run `team-builder upgrade --harness auggie --image team-builder-auggie:local`.
- `Unknown named credential`: COA named a credential that was not stored. Store
  it with `team-builder credential` and ask COA again.
- The agent is healthy but never replies, and its log shows
  `AUGMENT_SESSION_AUTH env var could not be parsed`: the stored credential is not
  plain session JSON, usually because the whole `auggie token print` output was
  saved. Extract the JSON as in [Fresh install](#fresh-install), step 2, store it
  under a new name, and switch the agent to it.
- The agent starts but every turn fails authentication: the Augment session has
  expired or was revoked. See
  [Switch to a new Augment session](#switch-to-a-new-augment-session).

## Upgrade an existing installation

For **v0.9.1**, follow the [upgrade, verification and rollback runbook](docs/runbooks/team-owner-dms-0.9.1.md).
Installing the wheel alone does not update the relay or OpenCode workers.
Team-owner DMs are an explicit operator opt-in, not an automatic permission change.

Install the new wheel in the VM's virtual environment, then run `team-builder upgrade`.
When managed instructions, configuration, or operation schemas change, updated
bundles take effect on each agent's next gateway restart. After a restart the
buzz-acp gateway opens a fresh agent session and feeds it recent channel
history; workspaces, skills and Buzz conversations are preserved.

**0.8.10** adds host commands for operating an installation: `status`,
`doctor`, `logs`, `agent`, `start`, `stop`, `backup`, `restore`, `remove`,
`export-credentials`, `import-credentials` and `prune` (see
[the user guide](docs/user-guide.md#8-operations)). They run from the wheel, so
installing it is enough to use them.

**Upgrading to 0.8.19:** `team-builder upgrade --relay` moves the relay to the new Buzz image (needed for `team-builder address set` with an https address); otherwise 0.8.x/0.7.x need only `team-builder upgrade --manager-only`:
the new release tools and runbook skill ship in each agent's managed bundle,
which the restarted manager rewrites before restarting only affected gateways;
worker containers and detached app servers are retained. A full `upgrade` also works.

**Upgrading to 0.7.0 from 0.6.x** moves every agent from the Hermes-native Buzz
adapter to `buzz-acp`. Run a full `team-builder upgrade` (not `--manager-only`,
which is refused while workers still run a pre-0.7.0 runtime): all agent
containers are recreated on the new runtime, which interrupts detached app
servers once. Earlier Hermes gateway sessions do not carry over; agents continue
from the visible channel history. Per-command `/approve` prompts no longer exist.
The harness images published with the release (pi, codex, devin, opencode and grok)
are recorded for lazy use on first agent start. A full `upgrade` also moves harnesses
that were on the previous release's published image to the new one, and recreates
their running agents. Harness images you supplied yourself (local builds or other
registries) are kept; update those with `upgrade --harness NAME --image REF`.
The command updates the manager and running agents, preserving identities, workspaces,
channels, and infrastructure volumes. It saves the previous Compose/config files under
`STATE/upgrades/`. Use `--runtime-image` for an explicit runtime image; `init` continues
to resume with saved image pins. An interrupted upgrade can be retried with the same
image. If readiness fails, inspect manager logs before retrying.
`upgrade --harness NAME --image REF` instead installs a harness image (`pi`,
`codex`, `opencode`, `devin`, `agy` or `auggie`) for agents on that runtime; it records the resolved image
in `config.json` and restarts the manager so running agents pick it up.

`upgrade` does not replace the Buzz relay image or change community addresses.
The new split-URL bootstrap is available for fresh installations; automatic
migration of an existing community to a different client URL is not implemented.

## Operation and recovery

Owner approval is only used for frozen change proposals (team or deployment
plans): reply `approve` directly to the proposal message. Agents run their tool
calls without per-command prompts, so no `/approve` or `/deny` command exists.

State defaults to `~/.local/state/team-builder/default`. Use a different
`--state-dir` and port for each community. Run the same `init` command again to
resume interrupted setup. If interruption happened before owner registration,
setup needs the owner key again; after registration, it does not.

Only the relay port is published. The default bind address is `0.0.0.0`; a specific
private-network IPv4 address is also supported. The advertised URL must use the
same port and a hostname/address reachable from the Buzz app. Loopback-only setup
and IPv6 are outside this version. Databases and the management HTTP service stay
inside the Compose network. This version uses private-network HTTP; domain and
certificate management are outside its scope.

```sh
docker compose -f ~/.local/state/team-builder/default/compose.yaml ps
docker compose -f ~/.local/state/team-builder/default/compose.yaml logs manager
docker logs CONTAINER_NAME_FOR_COA
```

Compose manages the infrastructure and manager. The manager creates agent
containers directly through Docker using installation-scoped labels; they are
not static Compose services. Use COA to stop ordinary agents. For whole-host
maintenance, stop the manager first, then stop containers selected by the
installation's `io.team-builder.project` label. Compose `down` alone does not stop
agent containers. Never use `down --volumes` when preserving community data.

Back up the installation directory and the installation's Postgres, Redis, MinIO,
and relay volumes together while services are stopped. Keep the original absolute
state path on restore. Docker restart policies recover containers after a host
restart; explicitly stopped and archived agents remain stopped. Partial operations
report their completed steps and can be retried using the original message.

The management service is a trusted host-level component because it holds the
Docker socket. Its API only accepts typed community operations. COA has the MCP
credential; ordinary agents have neither it nor Docker access. The service checks
signed Buzz authors and reply relationships independently of model claims. It
binds each authorized message to one operation batch. Interpreting a direct
owner instruction remains COA's responsibility; exact approval replies are checked
by the service for proposed batches.

## Development

```sh
pip install -e '.[dev]'
pytest -q
ruff check src tests
ruff format --check src tests
```

Unit tests cover signatures, access boundaries, proposals, retries, registration,
memberships, lifecycle operations, harness configuration, and the buzz-acp
gateway state machine. Linux integration instructions and recorded
validation results are in `docs/validation.md`.

Local `vm-repair/` artifacts are retained as historical recovery material and
excluded from publication. The new package does not import or run the old builder.

## Mission Control

Mission Control shows one community's agents, services, channels, projects,
repository announcements, operation outcomes, and recent activity metadata.
Owners can configure agents and restart their gateways. Community structure and
command approvals stay in Buzz; host maintenance stays in Docker Compose.

On the Linux host, after installing/upgrading to v0.5.0:

```bash
team-builder dashboard enable
team-builder dashboard status
```

The enable command prints a separate owner access key once. Open the printed
URL on your private network (normally the community hostname on port `3101`)
and sign in. Only the key verifier is stored in installation state. Existing
installations keep the dashboard disabled until explicitly enabled. Fresh setup
also supports `team-builder init --dashboard`.

```bash
# Optional address/port and private one-time key delivery file:
team-builder dashboard enable --bind 0.0.0.0 --port 3101 --key-output ~/mission-control.key
team-builder dashboard rotate-key --key-output ~/mission-control-new.key
team-builder dashboard disable
```

All commands accept `--state-dir`. Rotation immediately invalidates dashboard
sessions; sessions also expire after eight hours or a manager restart. Re-running
enable preserves an existing key. Use rotation if it was lost. Enabling/disabling
recreates only the manager when its published port changes; identities and
workspaces are preserved. The internal management/MCP port is never published.

Observations refresh every five seconds and are marked stale after fifteen
seconds without a new snapshot. Container state, Docker health, the gateway's
live event-loop probe, and Buzz connection state are separate observations.
Hermes' state-change timestamp can legitimately be old for an idle gateway.
Unavailable data is shown as unknown; channel/project registry records are
labelled separately from signed Buzz readbacks. The community view covers
managed channels/projects plus the authoritative community membership roster.

Recent message/tool entries show metadata only. Logs contain recognized,
sanctioned diagnostic summaries from the last 100 container log lines; commands,
transcripts, credentials, and arbitrary output are omitted. Inspect full logs
locally with Compose when deeper troubleshooting is needed. Metric samples stay
in memory for at most an hour and reset with the manager. Operation times show the last recorded update; historical entries without a
recorded timestamp are labeled Not recorded. All dashboard times, including logs,
use the browser’s local timezone, identified in the footer.

This version supports private-network HTTP, a single owner access key, and one
installation. Keep the dashboard on a trusted private network. It has no terminal,
credential editor, transcript viewer, or automatic recovery.

In **Agents**, open an agent and choose **Restart agent…**. Owner confirmation
restarts only the agent's gateway (buzz-acp plus the harness adapter), keeping
the container and detached app servers
running. Active agent turns, unsaved in-memory work, and attached terminal/PTY
sessions can be interrupted. Identity, configuration, history, and workspace files
are retained. Gateway restart terminates only the gateway process group; it does
not signal other app processes.

For app servers that must survive, launch them detached with their own log files:

```sh
nohup .venv/bin/streamlit run app.py --server.address 0.0.0.0 --server.port 18502 \
  > /work/streamlit.log 2>&1 < /dev/null &
```

Check existing listeners before relaunching apps after a gateway restart. Tool
process handles owned by the previous gateway are not restored. A full container
restart, stop, archive, image upgrade, or VM shutdown still stops all its processes.

Existing worker containers need a one-time runtime upgrade/container recreation to
install the stable supervisor. Schedule this when app interruption is acceptable.
The dashboard never falls back to restarting an old container; it reports that a
runtime upgrade is required. Only agents with running desired state can restart.
Watch gateway and Buzz health separately for reconnection; the result confirms the
new gateway process was launched, not that it is ready. Outcomes appear in Activity.


### Agent configuration

Open **Agents → an agent → Configure** to edit its display name, model, role
instructions, SOUL.md personality, built-in tools, managed skills, and MCP
connections. **Review changes** shows the before/after values; **Save and apply**
saves a new revision and restarts only the running agent's gateway. Active turns
may be interrupted; detached app servers remain in the container. Stopped agents
load the saved configuration on their next start.

The editor distinguishes the saved revision from the revision loaded by the last
witnessed gateway. Check gateway health for responsiveness. A pending apply retains
the saved revision and can be retried. Restore an old configuration by reviewing
and saving it as a new revision. Concurrent dashboard and COA edits fail with a
conflict instead of overwriting newer settings.

COA uses `inspect_agent_configuration`, then an owner-authorized `configure_agent`
operation with `expected_revision` and complete settings. `apply_agent_config`
retries activation. Existing `update_agent` operations also create revisions.
Ordinary agents cannot access these management tools.

Owners add immutable catalog entries in the configuration editor. Skills contain
Markdown instructions; new versions use new catalog IDs. MCP entries support
HTTP(S) endpoints with explicit allowed tool names (empty means none). For bearer
authentication, provision a named secret through `team-builder credential` first
(see `team-builder credential --help`), then enter only its name in the catalog.
Values are resolved into the assigned agent's private configuration and are never
returned by the editor. COA assigns approved catalog IDs; it cannot add arbitrary
MCP commands through these operations. COA retains its mandatory community
management connection, which ordinary agents never receive.

The prompt preview shows the managed SOUL.md layer, not Hermes' entire dynamic
system prompt. Managed skills supplement existing Hermes/project skills. Tool
selection controls exposure to the model; terminal access is not a security
sandbox. Remote MCP tools may themselves perform mutations.

Existing installations need a one-time worker image upgrade for the new loader.
This upgrade recreates containers and interrupts app servers. Afterward,
configuration-only changes reload gateways without recreating containers.

## Deployment management service

Team Builder includes a generic deployment service in its manager. The owner or
COA can assign any selected managed agent access to specific applications and
`staging` or `production` environments. Cody is one example assignee; the service
and production containers operate independently of agent identity and lifecycle.

The owner registers fixed application specifications, secrets, and immutable
releases through the CLI. Assign access with a `team-builder deployment` `grant`
request, or ask COA to use the owner-authorized `configure_deployment_access`
operation. The selected agent automatically receives scoped MCP tools for
inspection, deployment planning, owner-authorized deployment, restart, and
rollback. Access can be revoked or transferred without redeploying the application.

Mission Control → **Deployments** shows health, releases, persistent operations,
and sanitized diagnostic logs with local timestamps. Deployment actions and agent
access assignment currently use the CLI or Buzz rather than dashboard controls.

Start with the [UAT and production deployment user guide](docs/application-deployment-guide.md) for agent-led setup, automatic releases, approvals, and troubleshooting. Release agents (for example Cody for UAT and Oppo for production) propose application registrations, profiles, dependency attachments, CI import settings, grants and release policies for one-reply owner approval, and investigate, verify, retry and roll back automatic releases; the operator only supplies secret values. It uses HTI Research Admin as a worked example.

See the [deployment service guide](docs/deployments.md) for architecture,
[agent assignment and revocation](docs/deployments.md#assign-a-selected-agent),
the [MCP tool reference](docs/deployments.md#tools-available-to-assigned-agents),
and [deployment and recovery](docs/deployments.md#deployment-and-recovery).

CI-backed application releases: see [trusted GitHub Actions import and Cody/Oppo deployment approval](docs/deployments.md#ci-backed-releases-no-coa-required). No COA channel membership is required.

Version 0.6.0 supports [environment profiles and automated preflight](docs/deployments.md#environment-profiles-and-automated-preflight): provision named credentials once, then let the assigned agent propose a combined configuration-and-release plan. Mission Control shows profile references, prerequisite checks, and sanitized readiness reasons.

Automatic releases: [enable a standing UAT-to-production policy](docs/deployments.md#automatic-uat-acceptance-and-production-promotion) to remove routine owner approval and command entry. Acceptance evidence, scoped agent responsibility, bounded retries and status remain visible. Included in v0.6.0.
