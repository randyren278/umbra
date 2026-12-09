# Umbra plugin for Claude Code

Two help agents for people who use [Umbra](../../README.md):

- **umbra-doctor** runs read-only checks (version, update, sites file, daemon, logs, a test page) when something goes wrong, explains the likely cause, and writes a bug report you can send to Randy. It leaves out cookie values, tokens and page content.
- **umbra-site-setup** adds a site you sign in to. It cleans up the login link, opens Umbra's window so you can sign in, checks that the sign-in worked, and can turn on keep-signed-in.

Both agents run the `umbra` command, so Umbra has to be installed first ([install](../../docs/install.md)). The Umbra agent skill isn't part of this plugin. It comes with the app.

## Install

In Claude Code:

```
/plugin marketplace add randyren278/umbra
/plugin install umbra@umbra
```

Or from a shell: `claude plugin marketplace add randyren278/umbra`, then `claude plugin install umbra@umbra`.

## Use

Ask in plain words ("Umbra says Couldn't check for Canvas", "add my GitHub account to Umbra"), or call an agent by name: `@agent-umbra:umbra-doctor`, `@agent-umbra:umbra-site-setup`.
