#!/bin/zsh
# A worktree for one lane of parallel work, at exactly the commit given, on its own branch, with
# its own build/. Worktrees made by other tools have started from main instead of the commit asked
# for, so this checks HEAD before anyone works there.
#   scripts/lane.sh NAME [COMMIT]      default COMMIT: HEAD of this checkout
#   scripts/lane.sh --remove NAME      remove the worktree and its branch
set -eu
repo=${0:A:h:h}
if [[ ${1:-} == --remove ]]; then
    git -C $repo worktree remove --force $repo/.claude/worktrees/${2:?name}
    git -C $repo branch -D lane/$2
    exit 0
fi
name=${1:?usage: scripts/lane.sh NAME [COMMIT]}
sha=$(git -C $repo rev-parse --verify "${2:-HEAD}^{commit}")
dir=$repo/.claude/worktrees/$name
git -C $repo worktree add -q -b lane/$name $dir $sha
[[ $(git -C $dir rev-parse HEAD) == $sha ]] || { print -u2 "lane.sh: $dir is not at $sha"; exit 1 }
print $dir
