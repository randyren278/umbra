#!/bin/zsh
# PreToolUse on Bash, wired in .claude/settings.json so it guards every clone. It sees only the command as
# typed, so a script it allows (scripts/release.sh) may do what the command itself may not.
#   - A pull request merges by auto-merge once main's required checks pass, the gate's verdict among them: an
#     agent arms it (gh pr merge N --auto --merge) or disarms it, and never merges directly, through the API,
#     or with gh's --admin.
#   - No push to main (release.sh pushes its release commit itself); a force push only to a branch with an
#     open agent pull request.
#   - No change to branch protection or the repository's settings, and no deleted release: withdraw it.
# It fails closed: without jq, or with input it can't read, it denies.

deny() {  # the reasons hold no " or \, so they need no escaping, and no jq
  printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "merge-guard: %s"}}\n' "$1"
  exit 0
}

input=$(cat)
command -v jq >/dev/null || deny "jq is missing, so the command can't be read; nothing runs until it is installed"
cmd=$(print -r -- "$input" | jq -er '.tool_input.command | strings' 2>/dev/null) || deny "the hook input can't be read, so nothing runs"
cwd=$(print -r -- "$input" | jq -r '.cwd // empty' 2>/dev/null)
[[ -n $cwd ]] || cwd=$PWD

if print -r -- "$cmd" | grep -qE '\bgh\b[^|;&]*--admin\b'; then
  deny "gh with --admin is never run; a protected branch's rules apply to the agent too"
fi
if print -r -- "$cmd" | grep -qE '\bgh[[:space:]]+api\b[^|;&]*(pulls/[0-9]+/merge\b|mergePullRequest|enablePullRequestAutoMerge)'; then
  deny "a pull request merges by auto-merge once its checks pass: gh pr merge N --auto --merge, never directly"
fi
for seg in "${(@f)$(print -r -- "$cmd" | sed -E 's/(\|\||&&|[;|])/\n/g')}"; do
  if print -r -- "$seg" | grep -qE '\bgh[[:space:]]+pr[[:space:]]+merge\b' &&
     ! print -r -- "$seg" | grep -qE '(^|[[:space:]])--(auto|disable-auto)([[:space:]]|$)'; then
    deny "a pull request merges by auto-merge once its checks pass: gh pr merge N --auto --merge, never directly"
  fi
done
if print -r -- "$cmd" | grep -qE '\bgh[[:space:]]+release[[:space:]]+delete|\bgh[[:space:]]+api\b[^|;&]*(-X|--method)[[:space:]=]*DELETE[^|;&]*/releases/|\bgh[[:space:]]+api\b[^|;&]*/releases/[^|;&]*(-X|--method)[[:space:]=]*DELETE'; then
  deny "a published release is never deleted; withdraw it: gh release edit vX --prerelease"
fi
if print -r -- "$cmd" | grep -qE '\bgh[[:space:]]+(repo[[:space:]]+(edit|rename|archive|delete)|ruleset[[:space:]]+(create|edit|delete))\b'; then
  deny "the repository's settings are Randy's to change"
fi

# gh api that writes (a -X other than GET, or fields, which make it a POST) to protection or settings.
settings='branches/[^[:space:]]+/protection|/rulesets|/actions/permissions|/environments|/hooks|/collaborators|/keys\b|/secrets|/variables|/pages\b|/topics\b|/vulnerability-alerts|/automated-security-fixes|repos/[^/[:space:]]+/[^/[:space:]]+/?([[:space:]]|$)'
for seg in "${(@f)$(print -r -- "$cmd" | sed -E 's/(\|\||&&|[;|])/\n/g')}"; do
  if print -r -- "$seg" | grep -qE '\bgh[[:space:]]+api\b' && print -r -- "$seg" | grep -qE "$settings"; then
    if print -r -- "$seg" | grep -qE '(-X|--method)[[:space:]=]*(PUT|PATCH|POST|DELETE)\b' ||
       { print -r -- "$seg" | grep -qE '(^|[[:space:]])(-f|-F|--field|--raw-field|--input)([[:space:]=]|$)' &&
         ! print -r -- "$seg" | grep -qE '(-X|--method)[[:space:]=]*GET\b'; }; then
      deny "branch protection and the repository's settings are Randy's to change"
    fi
  fi
done

# git push: never to main; --force only to a branch with an open agent pull request.
here=$cwd
for seg in "${(@f)$(print -r -- "$cmd" | sed -E 's/(\|\||&&|[;|])/\n/g')}"; do
  words=(${(Q)${(z)seg}})
  [[ ${words[1]} == cd && -n ${words[2]} ]] && { target=${~words[2]}; [[ $target == /* ]] && here=$target || here=$here/$target; continue }
  dir=$here i=1
  [[ ${words[i]} == git ]] || continue
  (( i++ ))
  while [[ ${words[i]} == -C || ${words[i]} == -c ]]; do
    [[ ${words[i]} == -C ]] && { d=${~words[i+1]}; [[ $d == /* ]] && dir=$d || dir=$dir/$d }
    (( i += 2 ))
  done
  [[ ${words[i]} == push ]] || continue
  force=0 positional=()
  for w in "${(@)words[i+1,-1]}"; do
    case $w in
      --all|--mirror) deny "git push --all or --mirror pushes main; push your branch by name" ;;
      --force|--force-with-lease*|--force-if-includes) force=1 ;;
      --*) ;;
      -*) [[ $w == -*f* ]] && force=1 ;;
      *) positional+=($w) ;;
    esac
  done
  refspecs=("${(@)positional[2,-1]}")
  if (( ${#refspecs} == 0 )); then
    branch=$(git -C "$dir" symbolic-ref --short -q HEAD 2>/dev/null) || deny "a git push here names no branch, and none is checked out; name it"
    refspecs=($branch)
  fi
  for spec in "${refspecs[@]}"; do
    [[ $spec == +* ]] && force=1
    spec=${spec#+}
    dst=${spec#*:}
    if [[ $dst == HEAD || -z $dst ]]; then
      dst=$(git -C "$dir" symbolic-ref --short -q HEAD 2>/dev/null) || deny "git push HEAD from a detached checkout; name the branch"
    fi
    dst=${dst#refs/heads/}
    [[ $dst == main ]] && deny "nothing is pushed to main by hand; pull requests merge by auto-merge, and scripts/release.sh pushes a release"
  done
  if (( force )); then
    for spec in "${refspecs[@]}"; do
      dst=${${spec#+}#*:}
      [[ $dst == HEAD ]] && dst=$(git -C "$dir" symbolic-ref --short -q HEAD 2>/dev/null)
      dst=${dst#refs/heads/}
      dst=${dst//[\"\\]/}  # into the reason: no " or \
      labels=$(gh pr view "$dst" --json state,labels -q 'select(.state == "OPEN") | .labels[].name' 2>/dev/null) ||
        deny "a force push goes only to a branch with an open agent pull request; $dst has none"
      print -r -- "$labels" | grep -qx agent || deny "a force push goes only to a branch with an open agent pull request; $dst has none"
    done
  fi
done
exit 0
