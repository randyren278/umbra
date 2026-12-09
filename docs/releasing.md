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

When CI's tests fail, it publishes nothing. On GitHub's hosted runners a few tests fail at every commit since October, before 0.4.0 as well (two keep-signed-in tests, the native scroll handoff test and some capture-cancellation and transport timing tests); they pass on a Mac with a logged-in session. Until those are fixed, check `tests/run.sh` passes locally, then publish from a build of the tag:

```sh
make release   # on the tagged commit: dist/Umbra-0.4.0.zip and its .sha256
gh release create v0.4.0 dist/Umbra-0.4.0.zip dist/Umbra-0.4.0.zip.sha256 --title "Umbra v0.4.0" --notes-file notes.md --verify-tag
```

0.4.0 was published this way.

`make release` builds `build-release/Umbra.app` for arm64 and x86_64 with `-D UMBRA_RELEASE`, the flag that turns on update checks. `make build` and `make install` build only this Mac's architecture, without it. The install script and `umbra update` look for exactly these asset names, the zip made by `ditto -c -k --norsrc --noextattr --keepParent` and its `shasum -a 256` line, so keep them as they are.
