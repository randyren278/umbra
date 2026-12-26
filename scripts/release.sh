#!/bin/zsh
# Releases Umbra VERSION: sets it in Info.plist, commits "Release vVERSION", tags vVERSION with the
# subjects of the commits since the last tag as its notes, and pushes main and the tag. CI then tests
# the tag, builds the universal zip and attaches it to a GitHub Release whose notes are the tag's.
# Usage: scripts/release.sh [--dry-run] VERSION. --dry-run checks everything and changes nothing.
# Set UMBRA_RELEASE_AGENT=claude-code to add the Agent trailer to the release commit.
set -eu
cd ${0:A:h:h}
dry=0
[[ ${1:-} == --dry-run ]] && { dry=1; shift }
version=${1:-}
fail() { print -u2 "release: $*"; exit 1 }
run() { if (( dry )); then print "would run: ${(q-)@}"; else "$@"; fi }
plist() { /usr/libexec/PlistBuddy -c "$1" Info.plist }

[[ $version =~ '^[0-9]+\.[0-9]+\.[0-9]+$' ]] || fail "usage: scripts/release.sh [--dry-run] X.Y.Z"
current=$(plist 'Print :CFBundleShortVersionString')
new=(${(s:.:)version}) old=(${(s:.:)current})
for i in 1 2 3; do
    (( new[i] > old[i] )) && break
    (( new[i] < old[i] )) || [[ $i == 3 ]] && fail "$version is not newer than Info.plist's $current"
done

# A tag pushed while CI is disabled builds nothing, and re-enabling it later won't run for that tag.
state=$(gh api 'repos/{owner}/{repo}/actions/workflows/ci.yml' --jq .state 2>/dev/null || true)
if [[ -z $state ]]; then
    print -u2 "release: could not read the CI workflow's state with gh; check it is enabled"
elif [[ $state != active ]]; then
    print -u2 "release: the CI workflow is $state, so the tag would not build a release. Run: gh workflow enable CI"
    (( dry )) || exit 1
fi

[[ $(git symbolic-ref --short HEAD) == main ]] || fail "not on main"
# Tracked files only: the release commits Info.plist alone, so untracked notes (an agent's .claude/) never reach it.
[[ -z $(git status --porcelain --untracked-files=no) ]] || fail "the working tree has changes; commit or stash them first"
git fetch --quiet origin main
[[ $(git rev-parse HEAD) == $(git rev-parse origin/main) ]] || fail "main is not the same as origin/main; pull or push first"
git rev-parse -q --verify refs/tags/v$version >/dev/null && fail "tag v$version already exists"
[[ -z $(git ls-remote --tags origin refs/tags/v$version) ]] || fail "tag v$version already exists on origin"
last=$(git describe --tags --abbrev=0 --match 'v[0-9]*' 2>/dev/null || true)
notes=$(git log --no-merges --format='- %s' ${last:+$last..}HEAD)
[[ -n $notes ]] || fail "no commits since ${last:-the start}"

print "Releasing Umbra $current -> $version\n\n$notes\n"
run /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $version" Info.plist
if build=$(plist 'Print :CFBundleVersion' 2>/dev/null); then
    [[ $build == <-> ]] && build=$((build + 1)) || build=$version
    run /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $build" Info.plist
fi
trailer=()
[[ ${UMBRA_RELEASE_AGENT:-} == claude-code ]] && trailer=(-m 'Agent: claude-code')
run git commit --quiet -m "Release v$version" "${trailer[@]}" Info.plist
run git tag -a v$version -m "Umbra $version" -m "$notes"
run git push --atomic origin main v$version
(( dry )) && print "Dry run: nothing changed." || print "Pushed v$version. CI attaches the zip to the release: gh run watch"
