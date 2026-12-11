#!/bin/zsh
# Runs all of Umbra's tests (make test runs this): builds build/Umbra.app if it is missing or
# stale, then runs smoke.sh and the end-to-end suites (one-shots, daemon and sessions, MCP) against
# it. Every run uses throwaway profiles; the installed app and the default cookie store are never
# touched.
#   tests/run.sh [-v] [-k PATTERN]     UMBRA=/path/to/umbra tests/run.sh
# UMBRA_SHARD=i/N runs share i (from 0) of N, for N machines at once (CI): every Nth test of the two
# big suites, and whole smaller suites dealt out by their time on a CI runner, slowest first.
set -u
failed=0
typeset -F SECONDS
repo=${0:A:h:h}
default=$repo/build/Umbra.app/Contents/MacOS/umbra
export UMBRA=${UMBRA:-$default}
if [[ $UMBRA == $default ]]; then
    make -C $repo -s build >/dev/null || { print -u2 "run.sh: make build failed"; exit 1 }
fi
log=$(mktemp)
logos=$(mktemp -d)
export UMBRA_LOGOS=$logos
export UMBRA_UPDATES=off  # no suite asks GitHub; test_update.py serves its own releases
trap 'rm -f $log; rm -rf $logos' EXIT

shard=${UMBRA_SHARD:-0/1}
index=${shard%/*} count=${shard#*/}
export UMBRA_SHARD=$shard
# Seconds each smaller suite took on a hosted CI runner, to deal them out evenly.
weights=(test_runtime:85 test_execution:62 test_recipe_safety:45 test_learning_safety:40 test_recipes:25 test_learning:20 test_login_page:5 test_habits:10 test_activity:12 test_welcome:24 test_idle_cancel:29 test_observe:28 test_update:28 test_resource_cleanup:27
         test_condition_wait:26 test_semantic:26 test_capture_cancel:24 test_low_memory:22 mcp_conformance:21 test_frames:21
         test_process_metrics:20 test_request_identity:16 test_watch_cleanup:16 test_install:15 test_events:13
         test_observation_efficiency:12 test_benchmark_cleanup:10 test_mcp_runtime:9 test_transport_pressure:8
         test_failure_bundle:7 test_sdk:7 test_popup_ownership:6 test_headroom:1 test_triggers:12 test_routes:5 test_keepalive:30 test_observation:21 test_signed_out:16 test_surface:11 test_recovery:10 test_bench_observation:7 test_speed:3 test_records:8 test_explore:15 test_forms:12 test_database:10)
typeset -a load mine
for (( i = 0; i < count; i++ )); do load+=($(( i == 0 ? 15 : 0 ))); done  # share 0 also runs smoke.sh
for pair in $weights; do
    least=1
    for (( i = 2; i <= count; i++ )); do (( load[i] < load[least] )) && least=$i; done
    load[least]=$(( load[least] + ${pair#*:} ))
    (( least - 1 == index )) && mine+=(${pair%:*})
done

smoke=0 smoke_time=0
if (( index == 0 )); then
    print "== smoke.sh ($UMBRA)"
    start=$SECONDS
    $repo/tests/smoke.sh
    smoke=$?
    smoke_time=$((SECONDS - start))
fi

results=()
export UMBRA_SDK_BINARY=$UMBRA
export UMBRA_SDK_RUNTIME=1
for suite in test_umbra test_daemon $mine; do
    print "\n== $suite.py"
    start=$SECONDS
    python3 $repo/tests/$suite.py "$@" 2>&1 | tee $log
    code=${pipestatus[1]}
    ran=$(grep -Eo '^Ran [0-9]+ tests?' $log | grep -Eo '[0-9]+')
    skipped=$(grep -Eo 'skipped=[0-9]+' $log | grep -Eo '[0-9]+')
    results+=("$(printf '%-24s %s, %s tests%s (%.0fs)' $suite.py "$( ((code)) && print FAILED || print passed)" \
        "${ran:-?}" "${skipped:+, $skipped skipped}" $((SECONDS - start)))")
    (( code )) && failed=1
done

print "\n== summary (share $shard)"
(( index == 0 )) && printf '%-24s %s (%.0fs)\n' smoke.sh "$( ((smoke)) && print FAILED || print passed)" $smoke_time
print -l $results
printf 'total %.0fs\n' $SECONDS
(( smoke || failed )) && exit 1
exit 0
