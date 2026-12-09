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

CI splits the tests across four macOS runners at once (about 8 minutes) and publishes only when all four pass. If you ever need to publish by hand, build the tag and attach the same two files:

```sh
make release   # on the tagged commit: dist/Umbra-X.Y.Z.zip and its .sha256
gh release create vX.Y.Z dist/Umbra-X.Y.Z.zip dist/Umbra-X.Y.Z.zip.sha256 --title "Umbra vX.Y.Z" --notes-file notes.md --verify-tag
```

0.4.0 was published this way, while some tests still failed only on GitHub's runners (fixed in 0.4.1).

`make release` builds `build-release/Umbra.app` for arm64 and x86_64 with `-D UMBRA_RELEASE`, the flag that turns on update checks. `make build` and `make install` build only this Mac's architecture, without it. The install script and `umbra update` look for exactly these asset names, the zip made by `ditto -c -k --norsrc --noextattr --keepParent` and its `shasum -a 256` line, so keep them as they are.
