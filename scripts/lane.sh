#!/bin/zsh
# A worktree for one lane of parallel work, at exactly the commit given, on its own branch, with
# its own build/. Worktrees made by other tools have started from main instead of the commit asked
# for, so this checks HEAD before anyone works there.
#   scripts/lane.sh NAME [COMMIT] [--owns a,b/,c/*.py]   default COMMIT: HEAD of this checkout
#   scripts/lane.sh --remove NAME                       remove the worktree and its branch
# --owns records the paths the lane may change, outside the tree (git-path umbra-owns), where
# scripts/qwen/run.py reads them to fence its worker.
set -eu
repo=$(git -C ${0:A:h:h} rev-parse --path-format=absolute --git-common-dir)
repo=${repo:h}  # the main checkout, whichever worktree runs this
if [[ ${1:-} == --remove ]]; then
    git -C $repo worktree remove --force $repo/.claude/worktrees/${2:?name}
    git -C $repo branch -D lane/$2
    exit 0
fi
name=${1:?usage: scripts/lane.sh NAME [COMMIT] [--owns PATHS]}
shift
owns=
[[ ${1:-} == --owns ]] || { commit=${1:-HEAD}; (( $# )) && shift }
[[ ${1:-} == --owns ]] && owns=${2:?--owns PATHS}
sha=$(git -C ${0:A:h:h} rev-parse --verify "${commit:-HEAD}^{commit}")
dir=$repo/.claude/worktrees/$name
git -C $repo worktree add -q -b lane/$name $dir $sha
[[ $(git -C $dir rev-parse HEAD) == $sha ]] || { print -u2 "lane.sh: $dir is not at $sha"; exit 1 }
[[ -n $owns ]] && print -l ${(s:,:)owns} > $(git -C $dir rev-parse --path-format=absolute --git-path umbra-owns)
print $dir
