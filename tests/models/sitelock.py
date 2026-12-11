"""A site's turn (Sources/Gate.swift, used by keep-signed-in's tend and Check.run) and the read-modify-
write of sessions.json in tend (KeepSignedIn.swift). Every step is one main-thread turn.

The fixed protocol: the turn passes to the first waiter the moment it is released, so nobody overtakes
it; a timeout ends only its own turn and a late release does nothing; a tend loads its site's memory
inside its turn and saves it only while the turn is still its own. The flags turn each fix off, to show
what it prevents: `barge` lets a new caller in between a release and the waiter's start (SiteLock),
`crash` adds SiteLock's removeFirst before eaa08f8, which popped whenever a waiting list had ever
existed, `snapshot` loads sessions.json before asking for the turn (visitAll until now) and
`unguarded` saves after the turn timed out.
"""
from collections import namedtuple

from check import explore

N = 3  # callers for one site

# callers[i]: 0 idle, 1 waiting, 2 holding (or still working after its turn timed out), 3 done.
# owner: whose turn it is; handed: waiters handed the turn on the main queue, not started yet;
# gone[i]: i's turn ended; mem[i]: what i loaded; disk: sessions.json's count; saved: tends that wrote;
# listed: a waiting list was ever made (SiteLock kept it, empty).
State = namedtuple('State', 'callers owner waiting handed gone mem disk arrived started saved listed crashed')


def put(t, i, v):
    return t[:i] + (v,) + t[i + 1:]


def model(barge=False, crash=False, snapshot=False, unguarded=False, timeout=True, order=True):
    """`order=False` skips the first-come-first-served check, so a search reaches a deeper violation."""
    init = State((0,) * N, None, (), (), (False,) * N, (None,) * N, 0, (), (), 0, False, False)

    def start(s, i):
        return s._replace(callers=put(s.callers, i, 2), owner=i, started=s.started + (i,),
                          mem=s.mem if snapshot else put(s.mem, i, s.disk))

    def end(s, i):
        if s.gone[i]:
            return s
        s = s._replace(gone=put(s.gone, i, True))
        if s.owner != i:
            return s
        if not s.waiting:
            return s._replace(owner=None, crashed=crash and s.listed)
        return s._replace(owner=None if barge else s.waiting[0], waiting=s.waiting[1:], handed=s.handed + (s.waiting[0],))

    def actions(s):
        if s.crashed:
            return
        for i in range(N):
            if s.callers[i] == 0:
                t = s._replace(arrived=s.arrived + (i,), mem=put(s.mem, i, s.disk) if snapshot else s.mem)
                if s.owner is None and (barge or not s.handed):
                    yield f'caller {i} asks and gets the turn', start(t, i)
                else:
                    yield f'caller {i} asks and waits', t._replace(callers=put(s.callers, i, 1), waiting=s.waiting + (i,), listed=True)
            if s.callers[i] == 2:
                writes = unguarded or s.owner == i and not s.gone[i]
                t = s._replace(callers=put(s.callers, i, 3), disk=s.mem[i] + 1 if writes else s.disk, saved=s.saved + writes)
                yield f'caller {i} saves memory={s.mem[i] + 1 if writes else "(not its turn)"} and releases', end(t, i)
                if timeout and not s.gone[i]:
                    yield f"caller {i}'s turn times out while it works", end(s, i)
        if s.handed:
            nxt, t = s.handed[0], s._replace(handed=s.handed[1:])
            if s.owner not in (None, nxt):
                yield f'main queue runs caller {nxt}, but the turn is taken: it waits again', \
                    t._replace(waiting=s.waiting + (nxt,))
            else:
                yield f'main queue starts caller {nxt}', start(t, nxt)

    def invariant(s):
        if s.crashed:
            return 'removeFirst() on an empty array: daemon crash'
        holding = [i for i in range(N) if s.callers[i] == 2 and not s.gone[i]]
        if len(holding) > 1:
            return f'callers {holding} hold the turn at once'
        if order and s.started != s.arrived[:len(s.started)]:
            return f'not first come first served: arrived {s.arrived}, started {s.started}'

    def final(s):
        if any(c != 3 for c in s.callers):
            return f'a caller never ran: {s.callers}'
        if s.disk != s.saved:
            return f'lost update: {s.saved} tends saved but sessions.json counts {s.disk}'

    return explore(init, actions, invariant, final)


if __name__ == '__main__':
    from check import report
    report('gate', model())
    report('SiteLock before eaa08f8', model(barge=True, crash=True, timeout=False, order=False))
    report('SiteLock after eaa08f8', model(barge=True, timeout=False, order=False))
    report('SiteLock after eaa08f8, arrival order', model(barge=True, timeout=False))
    report('memory loaded before the turn', model(snapshot=True, timeout=False))
    report('saved after the turn timed out', model(unguarded=True))
