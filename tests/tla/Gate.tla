---- MODULE Gate ----
\* Gate (Sources/Gate.swift) for one key, on the main thread. Each caller takes one turn, numbered in
\* arrival order. A turn ends by release or by its timeout; a release after the timeout must be a no-op.
EXTENDS Naturals, Sequences

Callers == 1..3

VARIABLES holder, waiting, number, arrived, granted, phase, timedOut
vars == <<holder, waiting, number, arrived, granted, phase, timedOut>>

Range(s) == {s[i] : i \in DOMAIN s}

Init ==
    /\ holder = 0
    /\ waiting = <<>>
    /\ number = [c \in Callers |-> 0]
    /\ arrived = <<>>
    /\ granted = <<>>
    /\ phase = [c \in Callers |-> "out"]
    /\ timedOut = {}

\* run: the turn starts at once when nobody holds the key, else waits in order.
Run(c) ==
    /\ phase[c] = "out"
    /\ number' = [number EXCEPT ![c] = Len(arrived) + 1]
    /\ arrived' = Append(arrived, c)
    /\ UNCHANGED timedOut
    /\ IF holder = 0
       THEN /\ holder' = Len(arrived) + 1
            /\ granted' = Append(granted, c)
            /\ phase' = [phase EXCEPT ![c] = "holding"]
            /\ UNCHANGED waiting
       ELSE /\ waiting' = Append(waiting, c)
            /\ phase' = [phase EXCEPT ![c] = "waiting"]
            /\ UNCHANGED <<holder, granted>>

\* end(key, number): `guard holders[key] == number`, then the next waiter owns the turn at once.
End(n, ph) ==
    IF holder # n
    THEN /\ phase' = ph
         /\ UNCHANGED <<holder, waiting, granted>>
    ELSE IF waiting = <<>>
         THEN /\ holder' = 0
              /\ phase' = ph
              /\ UNCHANGED <<waiting, granted>>
         ELSE /\ holder' = number[Head(waiting)]
              /\ granted' = Append(granted, Head(waiting))
              /\ phase' = [ph EXCEPT ![Head(waiting)] = "holding"]
              /\ waiting' = Tail(waiting)

\* A holder can get stuck: it may release late, after its timeout, or never.
Stick(c) ==
    /\ phase[c] = "holding"
    /\ phase' = [phase EXCEPT ![c] = "stuck"]
    /\ UNCHANGED <<holder, waiting, number, arrived, granted, timedOut>>

\* Turn.release(): the caller is done with its turn, whether or not the turn is still its own.
Release(c) ==
    /\ phase[c] \in {"holding", "stuck"}
    /\ End(number[c], [phase EXCEPT ![c] = "done"])
    /\ UNCHANGED <<number, arrived, timedOut>>

\* The timer `after(timeout)` set when the turn started; the caller still thinks it holds the turn.
Timeout(c) ==
    /\ phase[c] \in {"holding", "stuck"} /\ c \notin timedOut /\ holder = number[c]
    /\ timedOut' = timedOut \cup {c}
    /\ End(number[c], phase)
    /\ UNCHANGED <<number, arrived>>

Next == \E c \in Callers : Run(c) \/ Stick(c) \/ Release(c) \/ Timeout(c)
Spec == Init /\ [][Next]_vars /\ \A c \in Callers : WF_vars(phase[c] = "holding" /\ Release(c)) /\ WF_vars(Timeout(c))

\* Turns go in arrival order.
InOrder == Len(granted) <= Len(arrived) /\ \A i \in 1..Len(granted) : granted[i] = arrived[i]
\* A caller that holds its turn and has not timed out is the holder: nobody ended its turn for it.
Owned == \A c \in Callers : phase[c] \in {"holding", "stuck"} /\ c \notin timedOut => holder = number[c]
\* At most one caller is the holder.
OneHolder == \A c, d \in Callers : c # d /\ holder # 0 => ~(holder = number[c] /\ holder = number[d])
Served == \A c \in Callers : phase[c] = "waiting" ~> c \in Range(granted)
====
