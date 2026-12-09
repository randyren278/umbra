# Releasing

CI builds every release from a version tag; the install script and `umbra update` then pick it up from GitHub Releases.

Once, turn the workflow on:

```sh
gh workflow enable CI
```

For each release, add the version's section to [CHANGELOG.md](../CHANGELOG.md), push it, then from a clean `main` that matches `origin/main`:

```sh
scripts/release.sh --dry-run 0.4.0   # runs the checks and prints the steps, changes nothing
scripts/release.sh 0.4.0
```

The script sets `CFBundleShortVersionString` in Info.plist to the new version and increments `CFBundleVersion`, commits "Release v0.4.0", tags `v0.4.0` and pushes `main` and the tag together. It stops before changing anything if the tree has changes, `main` differs from `origin/main`, the version isn't newer than Info.plist's, the tag exists, or CI is disabled.

CI runs the tests on the tag, checks the tag matches Info.plist, runs `make release` and attaches `Umbra-0.4.0.zip` and `Umbra-0.4.0.zip.sha256` to a GitHub Release with generated notes. Follow it with `gh run watch`.

`make release` builds `build-release/Umbra.app` for arm64 and x86_64 with `-D UMBRA_RELEASE`, the flag that turns on update checks. `make build` and `make install` build only this Mac's architecture, without it. The install script and `umbra update` look for exactly these asset names, the zip made by `ditto -c -k --norsrc --noextattr --keepParent` and its `shasum -a 256` line, so keep them as they are.
