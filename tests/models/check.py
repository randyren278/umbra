"""A tiny explicit-state checker: breadth-first over every interleaving, returning the shortest bad trace."""
from collections import deque


def explore(init, actions, invariant, final=None, limit=2_000_000):
    """(states seen, violation or None, the steps that reach it)."""
    seen, queue = {init: None}, deque([init])

    def trace(s):
        out = []
        while seen[s] is not None:
            s, label = seen[s]
            out.append(label)
        return out[::-1]

    while queue:
        s = queue.popleft()
        bad = invariant(s)
        if bad:
            return len(seen), bad, trace(s)
        steps = list(actions(s))
        if not steps and final:
            bad = final(s)
            if bad:
                return len(seen), bad, trace(s)
        for label, t in steps:
            if t not in seen:
                seen[t] = (s, label)
                queue.append(t)
                if len(seen) > limit:
                    return len(seen), 'state limit', []
    return len(seen), None, []


def report(name, result):
    n, bad, steps = result
    print(f'{name}: {n} states, ' + ('OK' if not bad else f'VIOLATION {bad}\n    ' + '\n    '.join(steps)))
