"""A row trigger's change-log cursor (Triggers.swift rowChanges, Database.swift changesAfter) against a
concurrent `sync` committing rows. Each SQL statement is atomic; nothing spans two statements.

As built since eaa08f8 the trigger reads the newest rowid first, then the changes up to it, and moves
its cursor to that rowid; reading the changes first (before) skips a row committed in between.
"""
from check import explore

SYNCS = 2


def model(last_first=True):
    # (committed change rows, syncs left, trigger pc, cursor, what the first read saw, delivered rows)
    # pc: 0 idle, 1 about to read, 2 read once
    init = (0, SYNCS, 0, 0, None, frozenset())

    def actions(s):
        log, left, pc, cursor, read, delivered = s
        if left:
            yield f'sync commits change #{log + 1}', (log + 1, left - 1, pc, cursor, read, delivered)
        if pc == 0:
            yield 'trigger check starts', (log, left, 1, cursor, None, delivered)
        elif pc == 1:
            if last_first:
                yield f'trigger reads last={log}', (log, left, 2, cursor, log, delivered)
            else:
                yield f'trigger reads changes {cursor + 1}..{log}', (log, left, 2, cursor, frozenset(range(cursor + 1, log + 1)), delivered)
        elif last_first:
            yield f'trigger reads changes {cursor + 1}..{read}, cursor={read}', (log, left, 0, read, None, delivered | set(range(cursor + 1, read + 1)))
        else:
            yield f'trigger reads last={log}, cursor={log}', (log, left, 0, log, None, delivered | read)

    def invariant(s):
        missed = set(range(1, s[3] + 1)) - s[5]
        if missed:
            return f'cursor at {s[3]} but change(s) {sorted(missed)} never delivered'

    return explore(init, actions, invariant)


if __name__ == '__main__':
    from check import report
    report('cursor, changes read first (before eaa08f8)', model(False))
    report('cursor, last rowid read first', model())
