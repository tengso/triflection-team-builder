#!/bin/sh
# Install one pinned harness ACP adapter inside the image.
set -eu

harness="$1"
pins=/opt/team-builder/harness.json

field() {
    python3 -c "import json; print(json.load(open('$pins'))['$1']['$2'])"
}

install_node() {
    curl -fsSL "$(field node url)" -o /tmp/node.tar.xz
    echo "$(field node sha256)  /tmp/node.tar.xz" | sha256sum -c -
    tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1
    rm /tmp/node.tar.xz
}

case "$harness" in
pi)
    install_node
    npm install -g "@earendil-works/pi-coding-agent@$(field pi version)" \
        "pi-acp@$(field pi_acp version)"
    npm cache clean --force
    pi-acp --version
    ;;
codex)
    install_node
    npm install -g "@agentclientprotocol/codex-acp@$(field codex_acp version)"
    npm cache clean --force
    codex-acp --version
    mkdir -p /usr/share/team-builder
    npm ls -g --depth=1 --json | python3 -c "
import json, sys
tree = json.load(sys.stdin)
deps = tree.get('dependencies', {})
nested = deps.get('@agentclientprotocol/codex-acp', {}).get('dependencies', {})
resolved = nested.get('@openai/codex', {}).get('version') \
    or deps.get('@openai/codex', {}).get('version') \
    or 'unknown'
open('/usr/share/team-builder/codex-runtime.txt', 'w').write(resolved + '\n')
"
    cat /usr/share/team-builder/codex-runtime.txt
    ;;
opencode)
    curl -fsSL --retry 3 "$(field opencode url)" -o /tmp/opencode.tar.gz
    echo "$(field opencode sha256)  /tmp/opencode.tar.gz" | sha256sum -c -
    tar -xzf /tmp/opencode.tar.gz -C /usr/local/bin opencode
    rm /tmp/opencode.tar.gz
    license=/usr/share/licenses/opencode/LICENSE
    mkdir -p /usr/share/licenses/opencode /etc/opencode
    curl -fsSL --retry 3 "$(field opencode license_url)" -o "$license"
    echo "$(field opencode license_sha256)  $license" | sha256sum -c -
    install -m 0644 /opt/team-builder/pkg/src/team_builder/resources/opencode.json /etc/opencode/opencode.json
    opencode --version | grep -F "$(field opencode version)"
    opencode acp --help >/dev/null
    ;;
devin)
    curl -fsSL "$(field devin url)" -o /tmp/devin.tar.gz
    echo "$(field devin sha256)  /tmp/devin.tar.gz" | sha256sum -c -
    mkdir -p /tmp/devin-cli
    tar -xzf /tmp/devin.tar.gz -C /tmp/devin-cli
    install -m 0755 /tmp/devin-cli/bin/devin /usr/local/bin/devin
    rm -rf /tmp/devin.tar.gz /tmp/devin-cli
    devin --version
    ;;
auggie)
    install_node
    npm install -g "@augmentcode/auggie@$(field auggie version)"
    npm cache clean --force
    auggie --version
    ;;
grok)
    curl -fsSL --retry 3 "$(field grok url)" -o /tmp/grok
    echo "$(field grok sha256)  /tmp/grok" | sha256sum -c -
    install -m 0755 /tmp/grok /usr/local/bin/grok
    rm /tmp/grok
    license=/usr/share/licenses/grok/LICENSE
    mkdir -p /usr/share/licenses/grok
    curl -fsSL --retry 3 "$(field grok license_url)" -o "$license"
    echo "$(field grok license_sha256)  $license" | sha256sum -c -
    GROK_DISABLE_AUTOUPDATER=1 grok --version | grep -F "$(field grok version)"
    GROK_DISABLE_AUTOUPDATER=1 grok agent --help >/dev/null
    ;;
agy)
    curl -fsSL --retry 3 "$(field agy url)" -o /tmp/agy.tar.gz
    echo "$(field agy sha512)  /tmp/agy.tar.gz" | sha512sum -c -
    mkdir -p /tmp/agy-cli
    tar -xzf /tmp/agy.tar.gz -C /tmp/agy-cli antigravity
    install -m 0755 /tmp/agy-cli/antigravity /usr/local/bin/agy
    rm -rf /tmp/agy.tar.gz /tmp/agy-cli
    agy --version | grep -Fx "$(field agy version)"
    agy acp --help >/dev/null
    ;;
*)
    echo "Unknown harness: $harness" >&2
    exit 1
    ;;
esac
