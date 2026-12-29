# Validation

The implementation was exercised on 11–12 September 2026 in a separate Ubuntu
`x86_64` deployment on the `ubuntu` OrbStack VM. Docker Engine was 29.8.0 and
Compose was 5.5.1. The existing HTI Research deployment and the old builder were
left unchanged.

## Results

- All 31 automated tests passed, along with Ruff lint and formatting checks.
- The distributable wheel built successfully with its runtime resources included.
- Fresh infrastructure setup and recovery from an interrupted bootstrap passed.
- Re-running `init --non-interactive --state-dir ...` after registration succeeded
  without an owner-key argument. Owner and agent identities were retained.
- COA connected to Buzz and exposed the management tools through Hermes MCP.
- A signed test-owner request made COA post a frozen proposal. A signed owner
  reply approved it, and COA created the requested channel and agent.
- The created agent published a valid ownership profile and complete managed-agent
  policy, joined its assigned channel as a bot, and was absent from the office
  until invited. When mentioned in Buzz, it replied `COA_SMOKE_OK` through the
  actual configured model provider.
- Office invitation, agent update, stop, start, membership removal, and archive
  passed against the real services. Repeating each authorized operation returned
  the stored result. Archive was checked against the relay-signed kind 13535 list;
  the workspace directory remained present.
- Local tests cover forged signatures, canonical HTTP host signing, reply
  ancestry, direct and proposed authorization, wrong-thread approvals, changed
  proposals, resource protection, retry persistence, secret exclusion, network
  preflight, provider mapping, and the HTTP authentication boundary.
- The final runtime rebuilt and resumed successfully without the owner key. The
  archived agent remained stopped after the manager restarted. A scan of the
  installation state found no persisted owner private key.
- The Buzz desktop displayed COA's ownership attribution and offered **Mention
  Chief of Agents** in the office composer. Selecting it inserted the correct
  mention. The draft was cleared without sending a message.
- Public NIP-11 metadata returned the configured name, `COA Smoke Test`.

The conversation test used OpenRouter with `moonshotai/kimi-k3`. Other provider
configuration paths have unit coverage; they were not tested with live credentials.
Signed discovery records, bot membership, and addressed-message delivery were
verified against the live relay. The visual picker check used COA; the lifecycle
test had already archived the child agent.

The desktop could not connect using the VM hostname, although a direct host HTTP
request succeeded. For the visual check only, the isolated community's host map
was temporarily switched to OrbStack's localhost forwarding. Its original host
was restored afterward. The existing desktop identity received temporary test
membership, which was revoked afterward; its original community and profile were
restored on screen. A saved localhost test connection remains in the desktop app.

## Reproduce on Linux

Install the project and development dependencies. Create an **isolated test**
community whose name contains `Smoke Test`; use a generated owner key, never a
community with real conversations. Bootstrap it using the normal `team-builder
init` command and a separate state directory and port.

```sh
pytest -q
ruff check src tests
ruff format --check src tests
sudo .venv/bin/python tests/integration/smoke.py \
  --state-dir /absolute/path/to/test-state \
  --owner-key-file /absolute/path/to/test-owner.key
```

The harness requires access to the Docker socket and UID-10000 workspace paths.
It posts test messages, uses the model provider, creates `smoke-dev` and
`smoke-engineer`, and archives that agent on success. Use a fresh test installation
for a second complete run after successful archival. An interrupted proposal can
be resumed. Run only one harness against an installation at a time.

## Published image validation — 2026-09-12

[Release workflow run 34666426450](https://github.com/tengso/triflection-team-builder/actions/runs/34666426450)
passed on a fresh Linux amd64 GitHub runner. It ran all 35 unit tests and lint
checks, built both images from pinned upstream sources, and verified Buzz CLI
startup and Hermes imports in a read-only container. It then bootstrapped an
isolated Compose installation, checked registration, office membership and COA
gateway readiness, and repeated setup without replacing identities or configuration.
Only after those checks passed did it publish the `0.1.0` tags.

An independent temporary Ubuntu VM installation also passed fresh bootstrap and
identity-preserving setup recovery using the published candidate runtime. Its
containers, volumes and generated keys were cleaned up afterward. The existing VM
deployment stayed healthy. Publication checks use a dummy provider credential;
they make no model calls. The live conversational validation recorded above was a
separate test.

The final installer wheel was also tested on Ubuntu with no image override flags.
Its pinned default images passed fresh bootstrap and setup recovery. Anonymous
Docker pulls succeeded for both released digests, and the `0.1.0` registry tags
were independently checked against the CI manifest. The wheel's packaged source
and resource files were compared byte-for-byte with the release checkout.

The installer pins the released Buzz and Hermes digests. The supporting MinIO
server and client use digest-pinned official Quay images because their Docker Hub
references rejected anonymous pulls; both Quay digests match the earlier VM inputs.

## Earlier local image inputs

These immutable image IDs were used for the original VM validation below. They
are local artifacts, not registry addresses. New installations use the published
images documented in [../packaging/README.md](../packaging/README.md).

| Input | Local image ID |
| --- | --- |
| Buzz relay | `sha256:649e9791b13929f38126d438111e9380dd8f68c6beb336bc93ddecac062f819a` |
| Hermes base | `sha256:bf6e766cddea3aad18c1190ec19b08e1fc4e064783cf8731910cd78e00dd9854` |

The Hermes base contains revision `d0df324862cb2244a40789a5ca45392165f1b950`
and the native Buzz adapter. The adapter patch is checked while building; an
incompatible source fails rather than silently losing message-author context.

Test source copy: `/home/ubuntu/agent_team/minimal-team-builder`.
Test state: `/home/ubuntu/.local/state/team-builder-smoke`.
Test Compose project: `tb-335d9adf-6ea` (port 3310).
Final built runtime: `sha256:b3f364bb64ec48e20e8d80ae5a3d936e19c9d499d360a8e6a03843be69d7626c`.
The isolated test containers are stopped; their state, workspaces, and volumes
remain available. The original deployment's containers were still healthy after
cleanup. Run the normal `init --non-interactive --state-dir ...` command to resume
the test installation.
The owner used for testing is a generated identity, separate from the user's Buzz
identity. No key or provider credential is included in this repository.

## 0.2.0 community management expansion

The local regression suite passes 45 tests, including native project CRUD and
repository references, human memberships/invite replay, credential secrecy and
provider persistence, cross-channel approval rejection, COA/office lifecycle,
and a state-preserving runtime upgrade.

A disposable Linux Compose deployment on the Ubuntu VM passed fresh bootstrap,
identity-preserving resume, and real relay validation of project create/update/
delete, invitation minting, human membership changes, public/private channel
changes, channel deletion, COA stop/start/archive, manager restart, and repeated
signed requests. Its generated owner identity and installation were deleted after
testing. Neither existing deployment was used for destructive test operations.

Run the same expanded protocol test with `EXERCISE_MANAGEMENT=1` when invoking
`tests/integration/bootstrap_images.py`. It only accepts the generated
`Image Smoke Test` community. This verifies relay/gateway behavior; it does not
make a paid model request or claim to validate new project workflows through a
live language-model conversation.

## Hosted deployments (2026-09-17)

- Builder: 120 tests passed; Ruff checks and formatting passed.
- Application main `9104be4c00f7c0e364fd86fd2e612c62518898c4`: 238 tests passed in a disposable image with no operational database credentials.
- Isolated Linux deployment: durable queue recovery, duplicate requests, actual service restart, image replacement, rollback, retained volume witness, snapshots and sanitized logs passed.
- Ubuntu production: UI and API healthy, UI reachable from workstation on 38502. Dashboard showed succeeded operation and timestamped service diagnostics; filter/keyboard clearing and desktop/mobile detail views checked.
- Live Cody deployment MCP and COA management schema verified. Agent container IDs, identities and channel memberships preserved; UAT health on 18502 still HTTP 200.
- This deployment uses a locally built pinned application image and local manager image; no new public image release was published.
- Production authentication/data configuration remains pending: the UAT checkout did not contain database credentials or users.yaml. Production dev-mode bypass is disabled. Container health is not evidence of working database access or user login.

## Separate client and internal URLs — 2026-09-17

- Python regression suite: 142 tests passed; Ruff checks and formatting passed.
- Built isolated Linux Buzz and manager/agent images with the internal-relay capability. Existing published image defaults were not changed.
- Fresh Compose bootstrap and identity-preserving resume passed with client URL `http://127.0.0.1:3340`, internal URL `http://relay:3000`, and server bind `127.0.0.1:3310`. No client tunnel was running during bootstrap.
- A temporary TCP tunnel from client port 3340 to server port 3310 passed public join-policy discovery and signed owner channel/registration queries. Authenticated community queries using an unknown host were rejected. Join policy itself is public deployment configuration.
- Internal HTTP and WebSocket authentication passed. Requests signed for the client origin were rejected on the internal origin; both routes retained the same authoritative community memberships.
- Internal invitation creation and a signed PNG upload returned client-facing invitation/media URLs.
- Dashboard authentication, gateway responsiveness, authoritative community readback, and secret-isolation checks passed in the temporary deployment.
- Configuration reload, skill changes, conflict/rollback handling, manager restart persistence, and detached application retention passed. The test deployment was removed; existing live container IDs remained unchanged.
- Test image IDs: Buzz `sha256:2d1bbee2b79df37bd53ceac586774670ef8f842ee9b3001c8364bfac7825a2a4`; runtime `sha256:c2cba7c2a48e4c1d631ae8600e42169c76e57ddedd3e34c5916d7e649bea7685`. These are local validation builds, not a new public release or a live deployment upgrade.

## Public v0.5.0 release — 2026-09-18

- GitHub image workflow [35222673342](https://github.com/tengso/triflection-team-builder/actions/runs/35222673342) passed the 142-test regression suite, lint/format checks, and isolated Compose bootstrap with the expanded community-management checks.
- Dashboard acceptance now waits for a collection started after preceding lifecycle operations, avoiding assertions against a cached pre-operation snapshot.
- Both release image tags and immutable digests are anonymously accessible. The installer bundles these verified digests.
- Installed the release wheel into a fresh Ubuntu virtual environment and ran isolated bootstrap without image override flags. Split client/internal connectivity, identity-preserving resume, dashboard access, configuration reload/rollback, and detached application retention passed.
- Temporary test resources were removed; all existing live container IDs remained unchanged. No live community upgrade was performed.
- Validation uses generated test identities and a dummy provider credential; no paid model calls were made.

## Agent proxy v0.5.1 — 2026-09-18

- 157 regression tests passed, including proxy URL validation, persisted environment bundles, disable/retry behavior, and the old-manager compatibility guard. Ruff checks and formatting passed.
- Image workflow [35300322694](https://github.com/tengso/triflection-team-builder/actions/runs/35300322694) passed isolated Linux bootstrap and community-management validation, plus proxy application/removal in a live Hermes gateway. The native model-provider proxy selector used the configured proxy and bypassed internal relay/manager URLs.
- The packaged installer passed a separate isolated Ubuntu test with v0.5.0 workers: a manager-only upgrade applied and removed proxy settings successfully. Worker containers were retained, and subsequent dashboard checks passed. Temporary test resources were removed.
- Both published image digests and release tags were verified anonymously. No real model-provider request or connection to the user's cloud proxy was made; reachability from that LXD installation must be checked there.

## Agent harnesses on buzz-acp — 2026-09-24

Run on the `sandbox2` OrbStack Ubuntu 24.04 `x86_64` VM. All five images were
rebuilt from the pinned sources with `prepare_images.py` and the packaging
Dockerfiles: buzz 408 MB, hermes 1.36 GB, pi 1.32 GB, codex 1.62 GB, devin
1.1 GB. The 176 unit tests passed locally (Ruff check/format clean).

`tests/integration/bootstrap_images.py` ran with all five `*_IMAGE` variables,
`EXERCISE_HARNESSES=1`, a real OpenRouter key (`PROVIDER_KEY_FILE`), and
`PROVIDER_MODEL=openrouter/auto` (`~/build-logs/bootstrap-acp12.log`). All 12
PASS lines: client tunnel, signed owner access, and unknown-host rejection;
agents bootstrapped without the tunnel; internal membership, host-bound
signatures, client-facing invites and media; owner-only read-only dashboard,
live gateway witness, community readback, and secret isolation; configuration
reload, skill assignment/removal, conflict, rollback, manager restart
persistence, and detached app retention; proxy application/removal in a live
gateway, native model routing, internal bypass, and container retention; codex,
hermes, and pi agents each answered a mention and recovered from a gateway-only
restart (3 PASS lines); COA answered an unmentioned owner office message via its
`rules.toml` subscription; harness gateway turns, gateway state, and restart
recovery; published image bootstrap, gateway readiness, and identity-preserving
resume.

Live replies through the real provider — codex: “Online and ready.”, hermes:
“Online and ready in Lab.”, pi: “Online and ready. I'm in Lab and reachable for
tasks here.”, and COA (unmentioned office message, answered after using its
`team` MCP tools): “Current team (4 agents, all running): Chief of Agents (me),
Harness codex, Harness hermes, Harness pi”.

Devin was skipped (`TEAM_BUILDER_DEVIN_CREDENTIAL` unset); its image build and
startup checks passed, but no live devin turn has been exercised.

The migration to upstream `buzz-acp` surfaced and fixed these defects: Hermes
must be installed with `--extra acp` to provide `hermes-acp`; `buzz-acp` requires
`ws://`/`wss://` relay URLs (managed HTTP URLs are rewritten); `--agent-args`
defaults to `acp`, so it is now passed explicitly for every harness; the
`pool::prompt` turn log lines are filtered out by the default `buzz_acp=info`
filter, so workers set `RUST_LOG=buzz_acp=info,pool=info`; reconnect marker
matching needed to recognise `relay reconnected to`/`reconnect succeeded` (a
connect marker wins over a reconnect marker on the same line); pi's
`models.json` treats a bare `apiKey` string as a literal key — env interpolation
needs `$VAR`, so the literal resolved key is written (0600) instead; pi's
OpenRouter base URL must be `https://openrouter.ai/api/v1`; agents must post
replies themselves with `buzz messages send --reply-to` because a turn's final
text is not delivered automatically — and Hermes needs `BUZZ_MANAGED_AGENT=1` so
its terminal subprocesses keep the `BUZZ_*` credentials; and `/tmp` is `noexec`
in the worker container, so the Pi launcher gets a `TMPDIR` under the state
directory.

Reproduce with:

```sh
PROVIDER_KEY_FILE=$HOME/.openrouter.key PROVIDER_MODEL=openrouter/auto \
  BUZZ_IMAGE=team-builder-buzz:local HERMES_IMAGE=team-builder-hermes:local \
  PI_IMAGE=team-builder-pi:local CODEX_IMAGE=team-builder-codex:local \
  DEVIN_IMAGE=team-builder-devin:local \
  EXERCISE_HARNESSES=1 \
  python tests/integration/bootstrap_images.py
```

Set `TEAM_BUILDER_DEVIN_CREDENTIAL` to a stored credential name to include
devin.

## Environment profiles — 2026-09-26

- 188 unit tests passed, including credential isolation, immutable profiles,
  credential rotation, approval binding, failed preflight without application
  mutations, scoped probes, rollback configuration retention, and sanitized
  health-check reasons. Ruff and JavaScript syntax checks passed.
- The Linux integration harness on `myresearch` used a uniquely named disposable
  application and network. It verified profile-backed deployment, generated API
  credentials, a read-only file mount, a real TCP helper probe, manager restart
  persistence, duplicate requests, container restart, release replacement,
  rollback, retained data, and sanitized observations/logs. It removed its own
  containers, volume and network afterward.
- Reproduce with an application image compatible with the harness and a built
  Hermes/manager image already loaded into the Linux Docker daemon:

  ```bash
  APPLICATION_IMAGE=sha256:YOUR_APPLICATION_IMAGE_ID \
  PREFLIGHT_IMAGE=YOUR_MANAGER_IMAGE \
    .venv/bin/python tests/integration/deployments.py
  ```

- Deployed the tested wheel in a local manager image on `myresearch` using a
  manager-only upgrade. Agent and application containers were retained. This is
  a deployment of the working tree, not a new published GitHub version.
- Provisioned separate staging and production profiles and verified credential,
  required-variable, file and MySQL TCP checks in both environments. No database
  grants, migrations or production application deployments were performed by
  this validation. Database authentication/schema and a real browser login remain
  application-level checks after an owner-approved rollout.

## Automatic UAT acceptance and production promotion — 26 September 2026

- Local validation: **200 tests passed**, Ruff checks/formatting passed, and the
  packaged dashboard JavaScript passed Node syntax validation. Coverage includes
  policy revocation, stale UAT evidence, agent isolation, bounded retries, durable
  restart/idempotency, failed acceptance, and notification retry deduplication.
- The isolated Linux deployment harness passed on `myresearch`, including profile
  deployment, restart persistence, rollback, retained data, automatic UAT checks,
  and promotion of identical images to production. Disposable resources were removed.
- Detached Docker checks now leave stdout/stderr unattached. Their output is not
  consumed; attaching those streams had contributed to an observed Docker FIFO
  stall on this host. The subsequent complete Linux run passed. This does not
  claim to fix every possible Docker/runtime stall.
- Deployed manager image `98a4a9617c89` and refreshed Cody/Oppo gateway configuration
  without replacing their containers. Recovered Windy's unhealthy gateway, which
  delayed manager bootstrap, without replacing its container.
- Enabled HTI's standing policy: Cody owns staging, Oppo owns production, both use
  `standard-v1`; notifications go to Production Operations. COA has no deployment
  access. The live `ci-35807996920-1` run completed successfully without a per-release
  owner approval. UAT applied its profile; already-matching healthy production
  containers were retained. Both environments passed UI HTTP, authenticated API,
  read-only MySQL schema access, and login-file structure checks. Two signed handoff
  notifications were delivered.
- These checks are mechanical acceptance, not exhaustive business validation or a
  browser login test. No database migrations or database grants were performed.
  Production keeps its separate login file. The change is installed from the
  working tree on this host; it is not a new published GitHub release.

## v0.6.0 release validation

GitHub Actions run `36244801711` passed on 26 September 2026, building source
`44cbe8b4de31876c666d82cfd3617738628a03cf`. The release wheel pins that run's
verified Buzz and Hermes digests. CI passed 200 tests and fresh Linux Compose
bootstrap, identity-preserving resume, tunnel/internal routing, dashboard
authentication and secret isolation, configuration/proxy reload, and assigned-agent
deployment proposal publication without COA membership.

The first candidate failed because Quay rejected the pinned MinIO dependency.
Unmodified cached Linux amd64 dependencies were mirrored into the existing public
package, verified for anonymous access, and pinned before the successful rerun.
The release includes the image archive and matching upstream source archives.

## v0.7.0 pre-release validation — 27 September 2026

Run on the `sandbox2` OrbStack Ubuntu 24.04 `x86_64` VM from the merged 0.7.0 tree
(v0.6.0 plus buzz-acp harnesses and the pi deployment CLI). 229 unit tests passed
on macOS and Linux; Ruff check and format passed. The local Hermes, pi, codex and
devin images were the earlier from-source builds refreshed with the 0.7.0 wheel and
the `io.team-builder.buzz-acp=1` label (a from-scratch rebuild was blocked by VM
egress); CI builds the release images from source.

- **Fresh install, live provider** (`bootstrap_images.py` with all five local
  images, `EXERCISE_HARNESSES=1`, `EXERCISE_MANAGEMENT=1`, an OpenRouter key and
  `openrouter/auto`): tunnel, internal routing, signatures, dashboard, configuration
  reload/rollback and proxy checks passed. Codex, Hermes and pi agents answered in
  thread through buzz-acp and recovered from gateway-only restarts. COA answered an
  unmentioned owner office message with the team roster. A pi agent granted staging
  access planned and proposed a deployment with the bundled CLI; the proposal was
  signed by the pi agent in its channel, the owner replied `approve`, and the job
  reached `succeeded`. In a separate run of the same code, management checks
  (agent-signed deployment proposals without COA, projects, invitations,
  memberships, COA lifecycle) passed.
- **Upgrade from the published v0.6.0 release:** installed the v0.6.0 wheel with
  its pinned images, created a Hermes worker, and confirmed it answered on the
  Hermes-native adapter. The 0.7.0 CLI refused `upgrade --manager-only` while
  workers ran the pre-0.7.0 runtime and left state unchanged. A full `upgrade`
  recreated the manager, COA and the worker on the 0.7.0 runtime; all became
  healthy, the worker's buzz-acp gateway state was `connected`, the worker answered
  a mention, and COA answered an unmentioned office message listing both agents.
  `upgrade --harness pi` then enabled a pi agent that answered in thread.
- Devin was not exercised live (no Devin credential).
- Test changes found by these runs: harness checks now run before the management
  exercise (which archives COA and deletes the office), and the management job
  assertion is scoped to its own application.
- The first publish run (`36292487498`) failed its management check with HTTP 429:
  the relay allows 300 API calls per identity per minute, and a burst of verified
  management operations reached 281–298 calls in one minute through the manager's
  identity on the VM, and more on the faster runner. The manager's relay client now
  waits for the quota window to reset and retries with freshly signed requests
  (bounded to two retries); Mission Control fails fast instead and caches agent
  registration reads, reducing its background polling. No images were promoted by
  the failed run.

## v0.7.0 release validation

GitHub Actions run `36294352917` passed on 27 September 2026, building source
`a30408b060ea2cb9efa5867202ef8e354b10c718`. It ran 234 unit tests and lint checks, built the Buzz, Hermes,
pi, codex and devin images from the pinned sources, and passed fresh Linux Compose
bootstrap, identity-preserving resume, tunnel/internal routing, dashboard
authentication and secret isolation, configuration/proxy reload, agent-signed
deployment proposals without COA membership, and community management before
promoting the `0.7.0` tags. All five release tags were verified for anonymous
pulls. The installer pins these digests, including the harness images for lazy
use on first agent start.

## v0.8.0 pre-release validation — agent-led releases

- 246 unit tests passed; Ruff check and format passed. New tests cover agent
  proposals through the real signature and approval checks, proposal scope,
  dependency-attachment guards, the manager-run CI importer, diagnostics gating,
  masked check output, on-demand verification with rate limiting, the three
  rollback modes, owner notices with host commands, p-tagged release notices,
  and the runbook/reserved skills.
- `sandbox2` (`bootstrap_images.py` with local images, `EXERCISE_AGENT_SETUP=1`,
  `EXERCISE_MANAGEMENT=1`): all PASS lines. A release agent's proposal was
  published through the relay under the agent's identity; nothing changed before
  the owner's `approve` reply; approval registered both environments, generated a
  credential, registered a profile, attached a third-party Redis container as the
  `ledger-db` dependency and granted access. Preflight reached the dependency,
  restored the attachment after it was disconnected, and exec output capture
  returned the exit code and output from a managed container. Management checks
  passed in the same run.
- The model-driven check that an agent-signed, p-tagged notice wakes another
  buzz-acp agent (`harnesses.py`) could not run: the VM lost outbound HTTPS.
  Owner mentions, which use the same p-tag dispatch, passed in every earlier live
  harness run. The release workflow now also runs the agent-setup exercise.

## v0.8.0 release validation

GitHub Actions run `36320393254` passed on 27 September 2026, building source
`c46072fa7dd88a1c092cdb846360fc80ec62dcfa`. It ran 246 unit tests and lint checks, built all five images
from the pinned sources, and passed fresh Linux Compose bootstrap, identity-
preserving resume, routing, dashboard, configuration/proxy reload, the new
agent-led setup exercise (agent-signed proposal through the relay, owner
approval, generated credential, dependency attachment and restore, exec output
capture), agent-signed deployment proposals and community management before
promoting the `0.8.0` tags. All five release tags were verified for anonymous
pulls, and the installer pins these digests.

### v0.8.0 post-release live validation (published images)

With outbound HTTPS restored, `sandbox2` ran `bootstrap_images.py` against the
five published `0.8.0` digests with a real OpenRouter key
(`EXERCISE_HARNESSES=1 EXERCISE_AGENT_SETUP=1 EXERCISE_MANAGEMENT=1`) and passed
every check (`BOOTSTRAP-EXIT=0`): codex, hermes and pi agents answered and
recovered from gateway restarts; COA answered an unmentioned office message; an
**agent-signed, p-tagged release notice woke another buzz-acp agent**, confirming
the 0.7.0 notice fix; a pi agent deployed through the deployment CLI after owner
approval; the agent-led setup exercise, agent-signed deployment proposals,
community management and identity-preserving resume all passed. Devin was
skipped for lack of a Devin credential. A duplicate agent-setup step in
`harnesses.py` that collided with `agent_setup.py` (same application ID) was
removed from the test suite.

## v0.8.1 — actionable deployment-tool errors

A live release agent (Cody, Hermes, `moonshotai/kimi-k3`) could not complete
agent-led setup on an 0.8.0 installation: every deployment tool call returned the
generic "Deployment request rejected" message. The server only passed through an
allowlist of pre-0.8.0 messages, so expected answers ("no access" before the
first approval) and schema errors in the agent's proposal (`op` instead of
`action`, a profile ID string instead of an object, a string `command`) were
hidden, and the agent concluded its grant had not propagated. 0.8.1 returns
controlled `ValueError` messages and field-path-only validation summaries (never
submitted values), validates proposals per operation with the failing index, and
puts an exact, test-validated JSON example in the release runbook. 249 unit tests
pass; the example and the agent's real malformed payload are regression tests.

GitHub Actions run `36686908585` passed for v0.8.1 (source `4d751c9472394f382e7035fa1de691558ce8d46e`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.1` tags were promoted.

## v0.8.2 — release agents wake for untagged approvals

On a live 0.8.1 installation the owner replied `approve` to Cody's setup proposal
from a Buzz client that sent the reply without a `p` tag. buzz-acp dispatches
only p-tagged messages to ordinary agents, so Cody never woke and the proposal
was never executed. Release agents now get a `rules.toml` with an
`owner-approvals` rule (owner-authored kind-9 messages whose content is exactly
`approve`) in addition to the mention rule; the manager still verifies that the
approval replies directly to the agent's own proposal. The live pi deployment
test now sends a bare, untagged `approve`: on `sandbox2` (published images plus
the patched manager) the pi agent woke and the deployment succeeded
(`BOOTSTRAP-EXIT=0`). 250 unit tests pass.

GitHub Actions run `36691007334` passed for v0.8.2 (source `964f7537a8f08e1220bfb9b6b89042bff50a87bc`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.2` tags were promoted.

## v0.8.3 — reliable reply delivery

On a live installation Cody executed an owner-approved proposal but its reply
never arrived: a long markdown reply embedded in shell quotes broke the
command (and tripped Hermes' nested-command security scan), and the fallback
passed a file path to `buzz messages send --content`, which posts the path as
the message. Agent instructions now say to write the reply to a file and send it
with `--content - < file`. Only `SOUL.md` changes (golden fixtures updated); 250
unit tests pass.

GitHub Actions run `37106429344` passed for v0.8.3 (source `c9d16c6ccd8d4e143471bb8171fdfdb031755184`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.3` tags were promoted.

## v0.8.4 — plan-based tools follow the plan's environment

A live release agent froze a `staging` plan but called `propose_deployment`
without `environment`, which defaulted to `production`; the manager answered
"Plan outside assigned scope" and the agent concluded its grant was stale.
`propose_deployment`, `execute_deployment`, `approve_deployment` and
`get_deployment_operation` now default to the referenced item's environment
(authorization applies to it as if passed), and an explicit mismatch names the
item's application/environment. 251 unit tests pass.

GitHub Actions run `37166910182` passed for v0.8.4 (source `d66eda042cb3973fc7986c607ef26760d7dda294`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.4` tags were promoted.

## v0.8.5 — visible CI import progress

A release agent checked `list_releases` while the manager was still downloading
a new 277 MB release artifact. The importer's `checked_at` only advanced after
the poll finished, so the agent concluded the new run had been skipped and asked
for the sync to be reset. The importer now records an `importing` marker
(release, commit, start time) before downloading; Mission Control and
`list_releases` (`ci_import`) report state `importing`, cleared on success or
failure and ignored after 30 minutes if an import crashed. The runbook explains
the few-minute delay. 252 unit tests pass.

GitHub Actions run `37258051396` passed for v0.8.5 (source `339dd6e16dd358ee7701c0d73e4ba897cd47dc26`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.5` tags were promoted.

## v0.8.6 — tolerate slow Docker hosts

On `research`, a shared host with a saturated disk, starting any container took
45–49 s. Connection-check probes allowed Docker 5 s to create, 5 s to start and
8 s to finish the helper container, so every TCP check reported a reachable
database as failed (verified by hand: the same connection succeeded in 2 ms once
the container was up), blocking preflight, deployments and the release policy.
Probe Docker calls now allow 120 s each, deployments wait up to 300 s for health
(was 120 s), and the agent MCP/CLI clients allow 240 s per request (Hermes allows
300 s per MCP tool call). 253 unit tests pass.

GitHub Actions run `37454927473` passed for v0.8.6 (source `852eed576b911e80499e51a200791c1dcbb74cf7`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.6` tags were promoted.

## v0.8.7 — stale release-policy proposals are rejected

On `research`, the production agent froze a whole-policy replacement at 11:12
(changing `production_profile`), the UAT agent's change of `staging_profile`
to `runtime-v6` was approved first, and the owner's later approval of the older
proposal silently reverted staging to `runtime-v5`. Policy changes now carry
`expected_version`; agent proposals must include it (`""` for a first policy),
a stale version is refused at proposal time, and at approval every policy change
in the proposal is checked before any of its operations runs, so a stale
proposal changes nothing. 254 unit tests pass.

GitHub Actions run `37464070894` passed for v0.8.7 (source `3df5c381c7d155c16708d0bc04cc321a701bf29a`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.7` tags were promoted.

## v0.8.8 — readable profiles and clear host-side errors

On `research`, agents could not change a profile without the owner: profiles are
immutable and each new ID must be complete, but `list_environment_profiles`
returned only variable names, so the release agents asked the owner to supply
every host, port and name. It now also returns each profile's non-secret
`values` and connection checks (credential values stay in credential files).
Separately, `team-builder deployment` turned every manager refusal into
"docker compose failed (exit 1)" with a traceback; it now prints the manager's
reason (e.g. "Credential exists; explicitly rotate it") and exits 1, and reports
Docker/connectivity problems separately. 257 unit tests pass.

GitHub Actions run `37595509676` passed for v0.8.8 (source `8c68f88eeee05e3af14b13800f69539609221e18`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.8` tags were promoted.

## v0.8.9 — profile and secret management in Mission Control

Owners can view, copy-and-edit (as a new ID), preflight and select release
profiles, redeploy the current release with a profile, and store, replace,
generate and (after re-entering the access key, sharing the login throttle)
reveal secrets in Mission Control. Every change and reveal is audited without
values. Covered by HTTP-level tests (session and same-origin boundary, the
full profile/secret lifecycle, reveal and its throttle, stale policy pages,
idempotent redeploy) and a browser pass over every flow. 262 unit tests pass.

GitHub Actions run `37715482834` passed for v0.8.9 (source `5a851240a239929555ca77d203ea4082220f4cfd`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.9` tags were promoted.

## v0.8.10 — host lifecycle commands

New host commands: `status`, `doctor`, `logs`, `agent list|start|stop|restart`,
`start`, `stop`, `backup [--keep N]`, `restore`, `remove`,
`export-credentials`, `import-credentials` and `prune`. Every Docker call has a
time limit and names a stuck daemon; `remove` disconnects outside containers
from team networks first and removes containers one at a time, avoiding the
daemon deadlock seen on sandbox2 when network-attached containers were removed
together. Root-owned state is read and deleted through a throwaway container
of the runtime image. 278 unit tests pass (call order, confirmation, backup
contents and retention, restore pre-checks and order, credential export of
current versions only, import reporting, prune selection, doctor findings).

Exercised on sandbox2 against real Docker with a disposable installation
(Postgres with data, HTTP relay, agent, app, preflight probe, root-only stored
credentials, an outside container on the app network): doctor (it caught a
crash-looping relay, diagnosed with `logs relay`), logs, agent
restart/stop/start, export-credentials, prune (removed the probe and an
unpinned image of a pinned repository, kept the pinned one), backup with
`--keep 2`, stop/start, remove, and restore (database rows from the dump,
volume contents and labels, workspace files, root-only ownership and modes,
and credentials all came back; a second restore was refused).
`import-credentials` uses the existing operator credential API and is covered
by unit tests.

GitHub Actions run `38147341386` passed for v0.8.10 (source `ee6d718f80318011c6c2911ed4cef388aebfb0bc`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.10` tags were promoted.

## v0.8.11 — Mission Control inside the web Buzz app, clearer setup errors

Mission Control now runs under a proxy path prefix (relative asset, API and
redirect paths; a session cookie scoped by the browser to the API path), may be
framed by its own origin, and checks same-origin requests with
`Sec-Fetch-Site` (falling back to Origin host = Host), so it works behind a
TLS-terminating gateway. The community owner can sign in, and confirm secret
reveals, by signing a single-use challenge (kind 27235, `u=mission-control`)
with their Buzz key; the embedding web Buzz page signs on request. The access
key remains a fallback; both share the login limit. Covered by HTTP tests
(owner login, replay, non-owner keys, wrong kind/age/audience, tampering,
reveal confirmation and purpose binding, proxy paths, framing, same-origin
rules) and an end-to-end browser run of a `BUZZ_MISSION_CONTROL=1` web build
behind the repository's nginx configurations, both at a loopback root and
under a gateway-style path prefix: automatic owner sign-in, a reveal confirmed
with the Buzz key, a non-owner member refused, and the access-key fallback.

Also: `init` checks key files before prompting and names the failing file;
other failures are described by type without secret values; failed service
starts list unhealthy services with redacted health and log lines and probe
the relay's network paths (a stale raw-table DROP rule left by a killed Docker
daemon blocked Redis on sandbox2); `doctor` runs the same probes.

GitHub Actions run `38353371157` passed for v0.8.11 (source `460ac46db1df5b01afe961df0480f36a346862f3`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.11` tags were promoted.

## v0.8.12 — Failure notices for a single release agent

A release policy may name one agent for both staging and production together
with a notification channel. With one agent there is no handoff and successful
runs post nothing; a blocked run posts a notice mentioning the agent, signed by
the manager's relay identity because `buzz-acp` drops self-authored events.
Covered by a unit test (no notice while active or after success; the blocked
notice is manager-signed and tags the agent) and the existing two-agent
notification tests.

GitHub Actions run `42181068210` passed for v0.8.12 (source `19443a518d723ccd3480f31c2e4670417a852012`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.12` tags were promoted.

## v0.8.13 — Owner approval before production

A release policy can set `production_approval` and an `approval_channel`. After
UAT passes, the run waits in `awaiting_approval`; the production agent's signed
request names the release, commit and UAT check results and mentions the owner.
Only the owner's direct `approve` reply (optionally after Buzz's verified agent
mention) in that channel deploys production; `reject` ends the run. A newer CI
release or policy change supersedes a pending request; UAT changed while waiting
blocks promotion; the production job is refused without a recorded approval.
Covered by unit tests (no production job or repeated request while waiting;
non-owner, other text and wrong-parent replies ignored; approve deploys;
reject; supersede; policy validation). Buzz reply events were checked on the
HTI relay to carry a `reply` e-tag marker.

GitHub Actions run `42336744326` passed for v0.8.13 (source `3542c4d49577b4d99fd020b237cfe48f2b30d2d0`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.13` tags were promoted.

## v0.8.14 — Approval replies anywhere in the request thread

The Buzz app on a relay without thread windows (pinned Buzz `c045321`) cannot
open a thread with no replies ("Relay did not serve a signed thread window"),
and its in-thread replies name the latest thread message, not the root, as
their `reply` target. The approval request now gets a first thread message from
the production agent, and the owner's `approve`/`reject` counts anywhere in the
request's thread (NIP-10 root, else lone reply), still owner-signed, in the
approval channel and after the request. Covered by unit tests (opener posted
once; a reply addressed to the opener approves; replies in another thread are
ignored). Both behaviours were reproduced on the HTI relay.

GitHub Actions run `42342015807` passed for v0.8.14 (source `84de134f82732275948347b7ef9c4e3a401e407d`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.14` tags were promoted.

## v0.8.15 — Agent address carried by a notify tag

The Buzz app used on HTI addresses a reply to an agent as "@Cody approve" with a
notify (`p`) tag for the agent and no `mention … agent-address` tag, so neither
proposal approvals nor production approval replies were recognized. Both now use
one helper that drops the leading "@Name" only when the named agent is tagged by
either form. Covered by unit tests (p-tag form approves a proposal and a
production request; text-only "@Name" and other agents' tags are still refused)
and by the owner's real signed reply from the HTI relay, which now reads
`approve`.

GitHub Actions run `42350067874` passed for v0.8.15 (source `22e0a591e369eb77ec3c8f462ef6f3e5b7bd06f9`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.15` tags were promoted.

## v0.8.16 — Technical-owner release agents

`configure_release_agent` gains `technical_owner`. The setting is stored on the
agent, so the generated instructions and release runbook (which replace the
"no migrations" rule with schema-ownership rules) survive regeneration. A new
agent tool, `run_service_command`, runs a command in a granted application
container with named environment credentials injected through a one-shot 0400
file that the wrapper deletes before running the command; output is masked.
Covered by unit tests (non-owner refused; scope, service, credential and
command validation; secret absent from exec arguments and output; rule text
switches and survives regeneration). The file copy was checked against the HTI
Docker engine.

GitHub Actions run `42800212667` passed for v0.8.16 (source `c8af964a737588582a74792c49202cd71297101f`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.16` tags were promoted.

## v0.8.17 — Plain variables for service commands

On HTI, Cody's first production schema run under v0.8.16 stopped because the
runbook told it to pass the schema-owner user name through `credentials`, and no
credential held a user name, so the profile's `MYSQL_USER=app_runtime` stayed in
place. `run_service_command` now accepts `env` for plain, non-secret variables
(validated names, string values, and never the same variable as a credential),
and the technical-owner rules show the exact `env` plus `credentials` form. The
pi deployment CLI now parses optional JSON parameters (`--credentials`, `--env`)
as JSON. Covered by unit tests (env reaches the one-shot file, invalid or
shadowing env refused, CLI and MCP send identical requests, rule text). The same
`MYSQL_USER=app_owner` override was confirmed on the HTI staging container
through Cody's own tool, connecting as `app_owner`.

GitHub Actions run `42939416510` passed for v0.8.17 (source `221f05e7ea856e5ca42a82f28506388c5c989760`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.17` tags were promoted.

## v0.8.18 — Agents read message attachments

On HTI, Cody could not see a screenshot posted by the owner: the image link names
the relay's advertised address (`http://127.0.0.1:3100/media/…`), which is the
agent container itself, and Hermes's vision tool refuses private addresses. Every
agent's generated instructions now say to download relay media first with
`buzz media get <sha256>.<ext> -o /work/…` (the hash form; the CLI refuses to
sign for a non-relay origin) and to open the local file. Checked on the HTI host
in Cody's container: the owner's 486,863-byte screenshot downloads as a valid PNG
with the agent's own credentials, Hermes's image source resolver accepts local
paths, and the team model (`kimi-k3` on DashScope) answers an image prompt.
Covered by the runtime golden snapshot (instruction text and managed bundle
hashes).

GitHub Actions run `42975591854` passed for v0.8.18 (source `f9099b42209f898f38340ffe27193b31d4815fe2`): tests, all five image builds, and the clean-runner bootstrap including agent-led setup, before the `0.8.18` tags were promoted.

GitHub Actions run `49953572598` passed for v0.8.19 (source `78e2531dad617caeeb0db3e473595df33e92a29c`): tests, all five image builds (Devin CLI 3000.17.20), and the clean-runner bootstrap, before the `0.8.19` tags were promoted. The Buzz image carries `io.team-builder.public-https=1` (internal authority signs plain `ws://`/`http://` under a `wss://` public address; `team-builder address set`).
