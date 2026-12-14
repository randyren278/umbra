#!/bin/zsh
# Runs Umbra's tests (make test runs this): builds build/Umbra.app if it is missing or stale, then
# runs smoke.sh and the end-to-end suites (one-shots, daemon and sessions, MCP) against it. Every
# run uses throwaway profiles; the installed app and the default cookie store are never touched.
#   tests/run.sh [-v] [-k PATTERN]       everything        UMBRA=/path/to/umbra tests/run.sh
#   tests/run.sh --fast [-v]             the unit tier, goldens and the quick suites against `make dev`
#                                        (build-dev/), in parallel lanes: under 2 minutes
#   tests/run.sh --only SUITE... [-v]    just these suites (smoke for smoke.sh), without test_umbra
#                                        and test_daemon unless named
# UMBRA_SHARD=i/N runs share i (from 0) of N, for N machines at once (CI): every Nth test of the two
# big suites, and whole smaller suites dealt out by their time, slowest first. Every run writes each
# whole suite's seconds to tests/.times, where the weights below come from.
set -u
typeset -F SECONDS
repo=${0:A:h:h}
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
export UMBRA_CHECK=1  # every umbra a suite starts logs `invariant:` lines, which the harness fails on
export UMBRA_SDK_BINARY=$UMBRA
export UMBRA_SDK_RUNTIME=1
trap 'rm -rf $work' EXIT

shard=${UMBRA_SHARD:-0/1}
index=${shard%/*} count=${shard#*/}
export UMBRA_SHARD=$shard
# Seconds each smaller suite took in a full local run (tests/.times), to deal them out evenly.
weights=(test_keepalive:191 test_explore:58 test_runtime:55 test_execution:51 test_welcome:24 test_resource_cleanup:24 test_update:32
         test_triggers:27 test_surface:26 test_idle_cancel:22 test_records:22 test_forms:20 test_capture_cancel:19 test_database:18
         mcp_conformance:17 test_observation:17 test_low_memory:16 test_observe:15 test_condition_wait:15 test_signed_out:15
         test_semantic:14 test_process_metrics:14 test_units:13 test_request_identity:12 test_routes:11 test_frames:10
         test_login_page:10 test_watch_cleanup:10 test_transport_pressure:10 test_benchmark_cleanup:9 test_recovery:9 test_activity:8
         test_install:8 test_events:8 test_habits:7 test_bench_observation:7 test_mcp_runtime:6 test_observation_efficiency:5
         test_sdk:5 test_failure_bundle:4 test_popup_ownership:3 test_speed:3 test_golden:2 test_headroom:1 test_compile:50 test_lint:4 test_gate:3 test_models:1 test_runner:1 test_mutate:1 test_qwen_lane:1 test_prose:2 test_safety:1 test_release:1 test_tla:10)
weights+=(smoke:8)  # not dealt: share 0 runs it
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
        python3 $repo/tests/$name.py "${args[@]}" 2>&1 | tee $log
        code=${pipestatus[1]}
    fi
    ran=$(grep -Eo '^Ran [0-9]+ tests?' $log | grep -Eo '[0-9]+')
    skipped=$(grep -Eo 'skipped=[0-9]+' $log | grep -Eo '[0-9]+')
    print "$name $code ${ran:--} ${skipped:-0} $((SECONDS - start))" >> $out
}

args=("$@")
results=$work/results
touch $results
case $mode in
fast)
    deal 3 '' $fast
    for (( i = 1; i <= 3; i++ )); do
        print "lane $i:${dealt[i]}"
        ( for s in ${=dealt[i]}; do suite $s $work/results-$i; done ) > $work/lane-$i.log 2>&1 &
    done
    wait
    for (( i = 1; i <= 3; i++ )); do print "\n==== lane $i"; cat $work/lane-$i.log; cat $work/results-$i >> $results 2>/dev/null; done
    ;;
only)
    for s in $only; do suite $s $results; done
    ;;
all)
    deal $count smoke ${${weights%:*}:#smoke}
    mine=(${=dealt[index + 1]})
    (( index == 0 )) && suite smoke $results
    for s in test_umbra test_daemon ${mine:#smoke}; do suite $s $results; done
    ;;
esac

failed=0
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
