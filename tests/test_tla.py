"""The TLA+ models of the daemon's concurrency (tests/tla/): TLC finds no error in them, finds one in
each model with a guard taken out, and every guard they assume is still in the code.

    TLA2TOOLS=/path/to/tla2tools.jar python3 tests/test_tla.py [-v]

TLC needs Java and tla2tools.jar; without them only the code check runs.
"""
import glob
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODELS = REPO / 'tests/tla'

# The code each model action stands for. A change to one of these lines changes what the model must say.
GUARDS = [
    ('Runtime.tla Finish', 'Sources/Runtime.swift', 'guard !job.finished else { return }'),
    ('Runtime.tla Finish', 'Sources/Runtime.swift', 'for child in Array(jobs) where child.args.string("_parent") == job.id'),
    ('Runtime.tla Start', 'Sources/Runtime.swift', 'if blocked.contains(job.lane) { continue }'),
    ('Runtime.tla Start', 'Sources/Runtime.swift', 'if active >= effectiveActiveLimit && !job.coordinator && !cleanup { continue }'),
    ('Runtime.tla Execute', 'Sources/Runtime.swift', 'guard let self, let job, !job.finished else { return }'),
    ('Runtime.tla Reply', 'Sources/Runtime.swift', 'Once("\\(job.command.name) replied twice")'),
    ('Runtime.tla Interrupt', 'Sources/Runtime.swift', 'finish(job, .failure(UmbraError(2, "request deadline elapsed in queue")), interrupt: true)'),
    ('Gate.tla Run', 'Sources/Gate.swift', 'guard holders[key] == nil else { return waiting[key, default: []].append((turns, timeout, work)) }'),
    ('Gate.tla End', 'Sources/Gate.swift', 'guard holders[key] == number else { return }'),
    ('Gate.tla End', 'Sources/Gate.swift', 'let next = queue.removeFirst()'),
    ('Gate.tla End', 'Sources/Gate.swift', 'holders[key] = next.number'),
    ('Gate.tla Timeout', 'Sources/Gate.swift', 'after(timeout) { [weak self] in self?.end(key, number) }'),
]

# Each guard taken out of a model, and what TLC must then report.
BROKEN = [
    ('Runtime', 'Runtime.cfg', 'LET now == {k \\in S : st[k] # "done"} IN', 'LET now == S IN', 'Invariant ReplyOnce is violated'),
    ('Runtime', 'Runtime2.cfg', '    /\\ ~\\E k \\in Jobs : st[k] = "started" /\\ LaneOf[k] = LaneOf[j]\n', '', 'Invariant LaneExclusive is violated'),
    ('Runtime', 'Runtime.cfg', 'Cardinality(Active) < Limit', 'Cardinality(Active) <= Limit', 'Invariant ActiveBound is violated'),
    ('Runtime', 'Runtime.cfg', 'Finish({j} \\cup Desc(j), TRUE)', 'Finish({j}, TRUE)', 'Invariant OrphanFree is violated'),
    ('Runtime', 'Runtime.cfg', ' /\\ \\A j \\in Jobs : WF_vars(Interrupt(j))', '', 'Temporal properties were violated'),
    ('Gate', 'Gate.cfg', '    IF holder # n\n', '    IF FALSE\n', 'Invariant Owned is violated'),
    ('Gate', 'Gate.cfg', "         ELSE /\\ holder' = number[Head(waiting)]", "         ELSE /\\ holder' = 0", 'Invariant Owned is violated'),
    ('Gate', 'Gate.cfg', "ELSE /\\ waiting' = Append(waiting, c)", "ELSE /\\ waiting' = <<c>> \\o waiting", 'Invariant InOrder is violated'),
    ('Gate', 'Gate.cfg', ' /\\ WF_vars(Timeout(c))', '', 'Temporal properties were violated'),
]


def java():
    for candidate in [os.environ.get('JAVA'), shutil.which('java'), *sorted(glob.glob('/opt/homebrew/opt/openjdk*/bin/java'))]:
        if candidate and subprocess.run([candidate, '-version'], capture_output=True).returncode == 0:
            return candidate
    return None


JAVA, JAR = java(), os.environ.get('TLA2TOOLS')
HAVE_TLC = bool(JAVA and JAR and Path(JAR).is_file())


def tlc(folder, module, config):
    with tempfile.TemporaryDirectory() as states:
        run = subprocess.run([JAVA, '-XX:+UseParallelGC', '-cp', JAR, 'tlc2.TLC', '-deadlock', '-workers', '4',
                              '-metadir', states, '-config', config, module],
                             cwd=folder, capture_output=True, text=True, timeout=300)
    return run.stdout + run.stderr


class CodeTests(unittest.TestCase):
    def test_every_guard_the_models_assume_is_in_the_code(self):
        for action, path, line in GUARDS:
            with self.subTest(action=action, line=line):
                self.assertTrue(line in (REPO / path).read_text(),
                                f'{path} no longer has `{line}`, which {action} models: change tests/tla to match, then GUARDS')


@unittest.skipUnless(HAVE_TLC, 'TLC needs Java and TLA2TOOLS=/path/to/tla2tools.jar')
class ModelTests(unittest.TestCase):
    def test_tlc_finds_no_error(self):
        for module, config in [('Runtime', 'Runtime.cfg'), ('Runtime', 'Runtime2.cfg'), ('Gate', 'Gate.cfg')]:
            with self.subTest(config=config):
                out = tlc(MODELS, module, config)
                self.assertIn('Model checking completed. No error has been found.', out, out[-2000:])

    def test_a_model_without_its_guard_fails(self):
        for module, config, guard, broken, expected in BROKEN:
            with self.subTest(module=module, guard=guard.strip()):
                with tempfile.TemporaryDirectory() as folder:
                    source = (MODELS / f'{module}.tla').read_text()
                    self.assertEqual(source.count(guard), 1, f'{module}.tla no longer has this guard; update BROKEN')
                    (Path(folder) / f'{module}.tla').write_text(source.replace(guard, broken))
                    shutil.copy(MODELS / config, folder)
                    out = tlc(folder, module, config)
                    self.assertIn(expected, out, out[-2000:])


if __name__ == '__main__':
    unittest.main()
