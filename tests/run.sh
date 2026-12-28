#!/bin/zsh
# Runs Umbra's tests (make test runs this): builds build/Umbra.app if it is missing or stale, then
# runs smoke.sh and the end-to-end suites (one-shots, daemon and sessions, MCP) against it. Every
# run uses throwaway profiles; the installed app and the default cookie store are never touched.
#   tests/run.sh [-v] [-k PATTERN]       everything        UMBRA=/path/to/umbra tests/run.sh
#   tests/run.sh --fast [-v]             the unit tier, goldens and the quick suites against `make dev`
#                                        (build-dev/), in parallel lanes: under 2 minutes
#   tests/run.sh --only SUITE... [-v]    just these suites (smoke for smoke.sh), without test_umbra
#                                        and test_daemon unless named. UMBRA_LANES=L runs L of
#                                        them at once: only for suites that open no browser
# UMBRA_SHARD=i/N runs share i (from 0) of N, for N machines at once (CI): every Nth test of the two
# big suites, and whole smaller suites dealt out by their CI time, slowest first. UMBRA_SELECT="SUITE ..."
# (CI's select job: scripts/affected.py) keeps only those suites, smoke.sh aside; empty runs every suite. Every run writes each
# whole suite's seconds to tests/.times, and each suite prints every test's seconds (unittest --durations 0).
set -u
typeset -F SECONDS
repo=${0:A:h:h}
# The suites' own swiftc calls use the Xcode the Makefile pins.
xcode=$($repo/scripts/xcode.sh 2>/dev/null) && export $xcode
mode=all
typeset -a only
if [[ ${1:-} == --fast ]]; then
    mode=fast; shift
elif [[ ${1:-} == --only ]]; then
    mode=only; shift
    while (( $# )) && [[ $1 != -* ]]; do only+=(${${1%.py}%.sh}); shift; done
    (( $#only )) || { print -u2 "usage: tests/run.sh --only SUITE... [-v]"; exit 64 }
fi

# -Onone timing would fail the suites that measure speed, so --fast runs none of them.
target=build build=build
[[ $mode == fast ]] && target=dev build=build-dev
default=$repo/$build/Umbra.app/Contents/MacOS/umbra
export UMBRA=${UMBRA:-$default}
if [[ $UMBRA == $default ]]; then
    make -C $repo -s $target >/dev/null || { print -u2 "run.sh: make $target failed"; exit 1 }
fi
work=$(mktemp -d)
mkdir $work/logos
export UMBRA_LOGOS=$work/logos
export UMBRA_UPDATES=off  # no suite asks GitHub; test_update.py serves its own releases
# No suite reaches GitHub (tests/offline.py): the fake gh first, no token, and an empty gh config.
export PATH=$repo/tests/offline:$PATH GH_CONFIG_DIR=$work/gh
mkdir $GH_CONFIG_DIR
unset GH_TOKEN GITHUB_TOKEN GH_ENTERPRISE_TOKEN GITHUB_ENTERPRISE_TOKEN
export UMBRA_CHECK=1  # every umbra a suite starts logs `invariant:` lines, which the harness fails on
export UMBRA_SDK_BINARY=$UMBRA
export UMBRA_SDK_RUNTIME=1
trap 'rm -rf $work' EXIT

shard=${UMBRA_SHARD:-0/1}
index=${shard%/*} count=${shard#*/}
export UMBRA_SHARD=$shard
lanes=${UMBRA_LANES:-1}
unset UMBRA_LANES  # test_runner.py runs copies of this script
# Seconds each smaller suite takes on a CI runner, to deal them out evenly: the mean of two runs on main
# (Dec 27). A suite of 5 s or more belongs here: one left out counts as 10 s.
# A local run is no guide: test_headroom takes 1 s here and 3 s there, test_keepalive 191 s and 372 s.
weights=(test_keepalive:372 test_compile:138 test_observation:138 test_ahead:117 test_execution:112
         test_runtime:81 test_frames:67 test_semantic:64 test_low_memory:63 test_explore:62 test_observe:61
         mcp_conformance:58 test_triggers:57 test_surface:50 test_forms:49 test_activity:48 test_recovery:46
         test_sdk:46 test_update:44 test_habits:43 test_doctor:42 test_capture_cancel:40 test_rollback:38
         test_resource_cleanup:34 test_idle_cancel:32 test_records:32 test_database:30 test_activity_window:28
         test_signed_out:28 test_login_page:27 test_welcome:26 test_condition_wait:25 test_events:24
         test_units:24 test_add_account:23 test_process_metrics:22 test_routes:22 test_watch_cleanup:20
         test_request_identity:18 test_popup_ownership:14 test_lint:12 test_mcp_runtime:12
         test_observation_efficiency:12 test_transport_pressure:12 test_bench_observation:11
         test_benchmark_cleanup:10 test_install:10 test_failure_bundle:8 test_prose:7 test_speed:7
         test_qwen_lane:6 test_release:6 test_gate:5 test_headroom:3 test_safety:3 test_golden:2 test_mutate:2
         test_runner:2 test_models:0 test_tla:0)
weights+=(smoke:60)  # not dealt: share 0 runs it
fast=(test_units test_golden test_gate test_models test_runner test_mutate test_qwen_lane test_prose test_safety test_release test_tla $repo/tests/test_lint.py(N:t:r) smoke mcp_conformance test_surface test_routes test_records
      test_database test_forms test_sdk)

weight() { local pair=${(M)weights:#${1}:*}; print ${${pair#*:}:-10} }

# Deals the suites after $1 and $2 to $1 bins, slowest first, each to the least loaded; $dealt[i]
# gets bin i's. $2, unless empty, goes to bin 1 first (share 0 runs smoke.sh).
typeset -a dealt
deal() {
    local bins=$1 suite least i; shift
    local -a load
    dealt=()
    for (( i = 1; i <= bins; i++ )); do load+=(0); dealt+=(''); done
    [[ -n $1 ]] && load[1]=$(weight $1) dealt[1]=" $1"
    shift
    for suite in ${(f)"$(for s in $@; do print $(weight $s) $s; done | sort -rn | cut -d' ' -f2)"}; do
        least=1
        for (( i = 2; i <= bins; i++ )); do (( load[i] < load[least] )) && least=$i; done
        load[least]=$(( load[least] + $(weight $suite) ))
        dealt[least]+=" $suite"
    done
}

# Runs one suite, appending "suite code ran skipped seconds" to $2.
suite() {
    local name=$1 out=$2 start=$SECONDS log=$work/$1.log code ran skipped
    if [[ $name == smoke ]]; then
        print "== smoke.sh ($UMBRA)"
        $repo/tests/smoke.sh 2>&1 | tee $log
        code=${pipestatus[1]}  # read right after the pipeline: `fi` replaces pipestatus with its own
    else
        print "\n== $name.py"
        python3 $repo/tests/$name.py --durations 0 "${args[@]}" 2>&1 | tee $log  # every test's seconds, for the flake table
        code=${pipestatus[1]}
    fi
    ran=$(grep -Eo '^Ran [0-9]+ tests?' $log | grep -Eo '[0-9]+')
    skipped=$(grep -Eo 'skipped=[0-9]+' $log | grep -Eo '[0-9]+')
    print "$name $code ${ran:--} ${skipped:-0} $((SECONDS - start))" >> $out
}

# Runs the suites after $1 in $1 lanes at once. A lane that dies leaves no line for the suites it never reached.
in_lanes() {
    local lanes=$1 i; shift
    deal $lanes '' $@
    for (( i = 1; i <= lanes; i++ )); do
        print "lane $i:${dealt[i]}"
        ( for s in ${=dealt[i]}; do suite $s $work/results-$i; done ) > $work/lane-$i.log 2>&1 &
    done
    wait
    for (( i = 1; i <= lanes; i++ )); do print "\n==== lane $i"; cat $work/lane-$i.log; cat $work/results-$i >> $results 2>/dev/null; done
    (( $(wc -l < $results) == $# )) || { print -u2 "run.sh: $(wc -l < $results) of $# suites reported"; failed=1 }
}

args=("$@")
failed=0
results=$work/results
touch $results
case $mode in
fast)
    in_lanes 3 $fast
    ;;
only)
    if (( lanes > 1 )); then in_lanes $lanes $only
    else for s in $only; do suite $s $results; done
    fi
    ;;
all)
    # Every suite file runs, weighed or not: a new suite missing from the weights still runs.
    suites=($repo/tests/(test_|mcp_)*.py(N:t:r))
    big=(test_umbra test_daemon)
    selected=(${=UMBRA_SELECT:-})
    (( $#selected )) && suites=(${suites:*selected}) big=(${big:*selected})
    deal $count smoke ${suites:#(test_umbra|test_daemon)}
    mine=(${=dealt[index + 1]})
    (( index == 0 )) && suite smoke $results
    for s in $big; do suite $s $results; done
    # A dealt suite runs whole here: under UMBRA_SHARD, test_umbra's loader would keep only its share.
    for s in ${mine:#smoke}; do UMBRA_SHARD=0/1 suite $s $results; done
    ;;
esac

print "\n== summary (${mode/all/share $shard})"
while read -r name code ran skipped seconds; do
    (( code )) && failed=1
    if [[ $name == smoke ]]; then
        printf '%-24s %s (%.0fs)\n' smoke.sh "$( ((code)) && print FAILED || print passed)" $seconds
    else
        printf '%-24s %s, %s tests%s (%.0fs)\n' $name.py "$( ((code)) && print FAILED || print passed)" $ran \
            "$( ((skipped)) && print ", $skipped skipped")" $seconds
    fi
done < $results
printf 'total %.0fs\n' $SECONDS

# A whole suite's time replaces its line in tests/.times; a share of a suite or a filtered run is no measure.
if (( count == 1 )) && [[ -z ${args:#-v} ]]; then
    typeset -A times
    [[ -f $repo/tests/.times ]] && while read -r name seconds; do times[$name]=$seconds; done < $repo/tests/.times
    while read -r name code ran skipped seconds; do times[$name]=$(printf '%.0f' $seconds); done < $results
    for name in ${(ko)times}; do print "$name $times[$name]"; done > $repo/tests/.times
fi
exit $failed
