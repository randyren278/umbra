"""A daemon's idle exit against a client arriving (Server.swift run/serve/handle/shutdown, call/spawnDaemon).
D1 has been idle past UMBRA_IDLE when the client shows up. Main-thread events are atomic; the serve
thread reads a request and queues `handle` on main as separate steps.

The fixed protocol: the idle check counts open connections (one is open from accept to close, so a
request read or still on its way counts), and a replacement daemon waits for the daemon lock longer
than the old one's exit cap. `counted=False` is the check as built before (only requests in flight);
`waits=False` is the replacement giving up after 2 s while the old one may take 5 s to exit.
Not modelled: the instant between the kernel queueing a connection and accept() returning it.
"""
from collections import namedtuple

from check import explore

R = 2  # the replacement's lock retries before it gives up, when it doesn't wait out the exit cap

# d1: run, shut (persisting, about to exit), gone. sock: whose socket file exists. conn: the client's
# connection to D1 is open; pend: its request is queued on main; infl: in flight.
State = namedtuple('State', 'd1 sock conn pend infl client d2 tries')


def model(counted=True, waits=True):
    init = State('run', 'd1', False, False, False, 'start', 'none', 0)

    def actions(s):
        if s.client == 'start':
            if s.sock == 'd1':
                yield 'client connects to D1 and sends', s._replace(conn=True, client='sent')
            else:
                yield 'client finds no socket and spawns D2', s._replace(client='waiting', d2='trying')
        if s.d1 != 'gone' and s.conn and s.client == 'sent' and not s.pend and not s.infl:
            yield 'serve thread reads the request and queues handle on main', s._replace(pend=True, client='queued')
        if s.d1 == 'run' and not s.infl and not (counted and (s.conn or s.pend)):
            yield 'D1 idle timer: unlink socket, shutdown (persist pending)', s._replace(d1='shut', sock='none')
        if s.d1 != 'gone' and s.pend:
            yield 'D1 main runs handle: inFlight += 1', s._replace(pend=False, infl=True)
        if s.d1 != 'gone' and s.infl:
            yield 'D1 replies; the client closes its connection', s._replace(infl=False, conn=False, client='replied')
        if s.d1 == 'shut':
            closed = s.client in ('sent', 'queued')
            yield 'D1 persist done: exit(0)', s._replace(d1='gone', pend=False, infl=False, conn=False, client='closed' if closed else s.client)
        if s.d2 == 'trying':
            if s.d1 == 'gone':
                yield 'D2 takes the daemon lock and listens', s._replace(sock='d2', d2='listening')
            elif not waits and s.tries < R:
                yield f'D2 lock busy, retry {s.tries + 1}', s._replace(tries=s.tries + 1)
            elif not waits:
                yield 'D2 gives up after 2 s and exits(0)', s._replace(d2='bowed')
        if s.client == 'waiting' and s.d2 == 'listening':
            yield 'client connects to D2 and gets its reply', s._replace(client='replied')

    def final(s):
        if s.client != 'replied':
            return f'client ends {s.client!r} (d1={s.d1}, d2={s.d2})'

    return explore(init, actions, lambda s: None, final)


if __name__ == '__main__':
    from check import report
    report('lifecycle as built', model(counted=False, waits=False))
    report('lifecycle, idle check counts connections', model(waits=False))
    report('lifecycle, both fixes', model())
