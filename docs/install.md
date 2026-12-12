# Install

You need macOS 14 Sonoma or later, on Apple Silicon or Intel.

```sh
curl -fsSL https://raw.githubusercontent.com/randyren278/umbra/main/install.sh | sh
```

The script downloads the latest release from GitHub, checks it against its SHA-256 checksum and its code signature, installs `Umbra.app` in `~/Applications` and links `~/.local/bin/umbra` to the binary inside it. If a daemon from an older copy is running, it's stopped first. If Claude Code (`~/.claude`) or Codex (`~/.codex`) is installed, it also links the [agent skill](#teach-your-agent) into its skills folder, leaving alone any `umbra` skill that's already there. Put `~/.local/bin` on your `PATH` if it isn't already, and check with `umbra --version`.

If Umbra is already installed, the script updates that copy where it is: the one your `umbra` command runs, else one in `/Applications` or `~/Applications`, and it names any other copy it finds instead of adding a third. Every daemon of the old copy stops first. An install that is already current downloads nothing. Skill links that point at an old clone of this repository move to the skill inside the app (the script prints how to undo it); a checkout with changes of its own stays linked, and a copied skill folder is kept aside. Running the script again is always safe.

To choose the place yourself, set the directories: `curl -fsSL … | APPDIR=~/Apps BINDIR=~/bin sh`.

Releases are universal and signed ad hoc, not notarized. The script and `umbra update` download outside a browser, so the app gets no quarantine flag and macOS runs it as is. If you download the zip from the Releases page in a browser instead, clear the flag before opening it: `xattr -dr com.apple.quarantine Umbra.app`.

## Updating

```sh
umbra update
```

It downloads and installs the latest release the same way, with the same checks, and stops the old daemon first. Umbra also checks for new releases itself, once a day, and whenever you open the Accounts window if it hasn't asked in the last hour: the window then shows an Update banner, and agents are told when an update exists. **Check for Updates** on the Settings page (the gear at the foot of the window's sidebar) asks right away. To have updates installed without asking, turn on **Install updates automatically** there, or run `umbra update --auto on` (`--auto off` turns it back off). `UMBRA_UPDATES=off` turns off every check. The first time you open Umbra after installing or updating, a short welcome plays and dissolves into the Accounts window; any key or click skips it, and `UMBRA_WELCOME=0` turns it off.

A build from source never checks by itself. There `umbra update` tells you to run `git pull && make install`, or to switch to releases by running the install script.

## From source

You need the Xcode Command Line Tools (`xcode-select --install`).

```sh
git clone https://github.com/randyren278/umbra.git
cd umbra
make install
```

`make install` builds `Umbra.app` for this Mac's architecture, copies it to `~/Applications` and links `~/.local/bin/umbra` to the binary inside it, stopping an older copy's daemon first. Nothing else on the system changes. To update, `git pull && make install`.

To install elsewhere, set the directories: `make install APPDIR=~/Apps BINDIR=~/bin`. `make uninstall` (with the same overrides) stops the daemon and removes the app, the link and any `keepSignedIn` launch agents; it works for either kind of install. Your sign-ins stay in `~/Library/WebKit/com.randyren.umbra/`; delete that folder to sign out everywhere. `scripts/doctor.sh` checks the macOS version, the compiler, the link, the binary and your sites file.


## Quick start

### From a shell

```sh
umbra open example.com              # loads and waits; prints title, URL and HTTP status
umbra snapshot --interactive        # the page as an outline with refs
umbra click "text=Learn more"       # trusted click; follows the navigation
umbra markdown --main               # read the main content as markdown
umbra stop                          # optional: the daemon also exits after 15 idle minutes
```

The first command starts the daemon, and every command after that reuses it. `umbra help <command>` lists a command's parameters, and `umbra schema` prints every command as JSON.

### Over MCP

`umbra mcp` is a stdio MCP server whose tools are Umbra's commands, run against the same daemon and tabs as the CLI. Print the setup for your install:

```sh
umbra mcp --print-config
```

It prints ready-to-run lines for Claude Code and Codex and JSON blocks for Claude Desktop and Cursor, using the full path of your `umbra`. For the default install:

```sh
claude mcp add --scope user umbra -- ~/Applications/Umbra.app/Contents/MacOS/umbra mcp   # Claude Code
codex mcp add umbra -- ~/Applications/Umbra.app/Contents/MacOS/umbra mcp                 # Codex
```

Leave out `--scope user` to add it to the current project only. [docs/mcp.md](mcp.md) covers the other clients, profiles, image results and progress for long calls.

### Teach your agent

[`skill/SKILL.md`](../skill/SKILL.md) is an agent skill for background web work and explicit Umbra requests. It teaches the loop, the targets, waiting, sign-in and handoff, and the rules. Opening a website or local HTML preview for the user stays in their normal browser. Claude Code and Codex both load it from their skills folder.

The skill ships inside the app, at `Umbra.app/Contents/Resources/skill`, so each update brings the matching version. The install script links it for you. After `make install`, link it yourself (or link `$PWD/skill` to follow your checkout instead):

```sh
mkdir -p ~/.claude/skills ~/.codex/skills
ln -s ~/Applications/Umbra.app/Contents/Resources/skill ~/.claude/skills/umbra    # Claude Code
ln -s ~/Applications/Umbra.app/Contents/Resources/skill ~/.codex/skills/umbra     # Codex
```

<!-- umbra-figure: docs-install-facts-05218ac2b9 -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-install-facts-05218ac2b9-1-mobile-246feec9ac.svg">
  <img src="../assets/docs/docs-install-facts-05218ac2b9-1-2fb7e962fe.svg" width="100%" alt="Teach your agent. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

In the [agent eval](evaluation/README.md), with nothing about the skill in the task prompt (only the standing `AGENTS.md` rule that names it), Codex read the installed skill in all 14 runs.

</details>
<!-- /umbra-figure -->

For other agents, [docs/agents.md](agents.md) has a short block to paste into `AGENTS.md` or a system prompt.

### Help agents for Claude Code

A Claude Code plugin in this repository adds two agents: **umbra-doctor** checks what's wrong and writes a bug report without cookie values, and **umbra-site-setup** adds a site and checks the sign-in sticks.

```
/plugin marketplace add randyren278/umbra
/plugin install umbra@umbra
```
