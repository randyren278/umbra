---- MODULE Runtime ----
\* Runtime.submit, drain and finish (Sources/Runtime.swift), on the main thread, so each action is atomic.
\* Job 1 is a coordinator (a batch): its own lane, never counted against the active limit. Jobs 2 and 3
\* share a tab's lane; job 2 is job 1's child, as a batch step is. Job 4 has a lane of its own, so the
\* active limit (Limit = 1) and the lane (Limit = 2) each have a case only they decide.
EXTENDS Naturals, FiniteSets

CONSTANT Limit
Jobs == 1..4
Coord == {1}
LaneOf == [j \in Jobs |-> CASE j = 1 -> "coordinator" [] j = 4 -> "other" [] OTHER -> "tab"]
ParentOf == [j \in Jobs |-> IF j = 2 THEN 1 ELSE 0]

VARIABLES st, replies, interrupted, executing, cmdReplied
vars == <<st, replies, interrupted, executing, cmdReplied>>

Live(j) == st[j] \in {"queued", "started"}
Active == {j \in Jobs \ Coord : st[j] = "started"}

RECURSIVE Desc(_)
Desc(j) == LET kids == {k \in Jobs : ParentOf[k] = j /\ Live(k)} IN kids \cup UNION {Desc(k) : k \in kids}

\* finish(job, result, interrupt): `guard !job.finished`, then every live descendant on interrupt.
Finish(S, intr) ==
    LET now == {k \in S : st[k] # "done"} IN
    /\ st' = [k \in Jobs |-> IF k \in now THEN "done" ELSE st[k]]
    /\ replies' = [k \in Jobs |-> IF k \in now THEN replies[k] + 1 ELSE replies[k]]
    /\ interrupted' = [k \in Jobs |-> IF k \in now THEN intr ELSE interrupted[k]]

Init ==
    /\ st = [j \in Jobs |-> "idle"]
    /\ replies = [j \in Jobs |-> 0]
    /\ interrupted = [j \in Jobs |-> FALSE]
    /\ executing = [j \in Jobs |-> FALSE]
    /\ cmdReplied = [j \in Jobs |-> FALSE]

\* submit: a child needs a live parent, or it is answered at once.
Submit(j) ==
    /\ st[j] = "idle"
    /\ IF ParentOf[j] = 0 \/ Live(ParentOf[j])
       THEN /\ st' = [st EXCEPT ![j] = "queued"]
            /\ UNCHANGED <<replies, interrupted>>
       ELSE Finish({j}, FALSE)
    /\ UNCHANGED <<executing, cmdReplied>>

\* drain: `blocked.contains(job.lane)` and `active >= effectiveActiveLimit && !job.coordinator`.
Start(j) ==
    /\ st[j] = "queued"
    /\ ~\E k \in Jobs : st[k] = "started" /\ LaneOf[k] = LaneOf[j]
    /\ j \in Coord \/ Cardinality(Active) < Limit
    /\ st' = [st EXCEPT ![j] = "started"]
    /\ UNCHANGED <<replies, interrupted, executing, cmdReplied>>

\* tab.wake(then: execute) runs later; execute's `!job.finished` keeps a finished job from running.
Execute(j) ==
    /\ st[j] = "started" /\ ~executing[j]
    /\ executing' = [executing EXCEPT ![j] = TRUE]
    /\ UNCHANGED <<st, replies, interrupted, cmdReplied>>

\* The command's own reply, through its Once: it may come after a deadline already finished the job.
Reply(j) ==
    /\ executing[j] /\ ~cmdReplied[j]
    /\ cmdReplied' = [cmdReplied EXCEPT ![j] = TRUE]
    /\ Finish({j}, FALSE)
    /\ UNCHANGED executing

\* The deadline timer, drain's "deadline elapsed in queue", or a cancel: finish with interrupt.
Interrupt(j) ==
    /\ Live(j)
    /\ Finish({j} \cup Desc(j), TRUE)
    /\ UNCHANGED <<executing, cmdReplied>>

Next == \E j \in Jobs : Submit(j) \/ Start(j) \/ Execute(j) \/ Reply(j) \/ Interrupt(j)
Spec == Init /\ [][Next]_vars /\ \A j \in Jobs : WF_vars(Interrupt(j))

ReplyOnce == \A j \in Jobs : replies[j] <= 1
DoneReplied == \A j \in Jobs : st[j] = "done" <=> replies[j] = 1
LaneExclusive == \A j, k \in Jobs : j # k /\ st[j] = "started" /\ st[k] = "started" => LaneOf[j] # LaneOf[k]
ActiveBound == Cardinality(Active) <= Limit
OrphanFree == \A k \in Jobs : ParentOf[k] # 0 /\ interrupted[ParentOf[k]] => ~Live(k)
Answered == \A j \in Jobs : Live(j) ~> st[j] = "done"
====
