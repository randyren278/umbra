"""scripts/verify.py: the feature map holds -- every command belongs to exactly one feature, every
suite a feature names exists, and every suite some feature names."""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('verify', Path(__file__).resolve().parent.parent / 'scripts/verify.py')
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

REPO = Path(__file__).resolve().parent.parent


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # lands in $TMPDIR, inside the worktree
        self.addCleanup(self.tmp.cleanup)

    def build(self, commands, suites):
        """A fake repository: a golden schema with these commands, an empty tests/test_<suite>.py per suite."""
        root = Path(self.tmp.name)
        (root / 'tests' / 'golden').mkdir(parents=True)
        (root / 'tests' / 'golden' / 'schema.json').write_text(json.dumps({'commands': [{'name': c} for c in commands]}))
        for suite in suites:
            (root / 'tests' / f'{suite}.py').write_text('')
        return root

    def test_a_map_where_every_command_has_one_feature_and_every_suite_is_named_holds(self):
        root = self.build(['open', 'click'], ['test_alpha'])
        features = {'alpha': {'commands': ['open', 'click'], 'tests': ['test_alpha', 'smoke', 'mcp_conformance']}}
        self.assertEqual(verify.problems(root, features), [])

    def test_a_command_no_feature_owns_is_named(self):
        root = self.build(['open', 'click'], ['test_alpha'])
        features = {'alpha': {'commands': ['open'], 'tests': ['test_alpha', 'smoke', 'mcp_conformance']}}
        self.assertEqual(verify.problems(root, features), ['click: no feature owns it'])

    def test_a_command_two_features_own_is_named_with_both_owners(self):
        root = self.build(['open', 'click'], ['test_alpha'])
        features = {'a': {'commands': ['open', 'click'], 'tests': ['test_alpha', 'smoke', 'mcp_conformance']},
                    'b': {'commands': ['click'], 'tests': []}}
        self.assertEqual(verify.problems(root, features), ['click: owned by a, b; one feature only'])

    def test_a_feature_owning_a_name_that_is_not_a_command_is_named(self):
        root = self.build(['open', 'click'], ['test_alpha'])
        features = {'alpha': {'commands': ['open', 'click', 'tap'], 'tests': ['test_alpha', 'smoke', 'mcp_conformance']}}
        self.assertEqual(verify.problems(root, features), ['tap: not a command'])

    def test_a_feature_naming_a_suite_that_does_not_exist_is_named(self):
        root = self.build(['open', 'click'], ['test_alpha'])
        features = {'alpha': {'commands': ['open', 'click'],
                              'tests': ['test_alpha', 'smoke', 'mcp_conformance', 'test_gone']}}
        self.assertEqual(verify.problems(root, features), ['alpha: test_gone is not a suite'])

    def test_a_suite_no_feature_names_is_named(self):
        root = self.build(['open', 'click'], ['test_alpha', 'test_beta'])
        features = {'alpha': {'commands': ['open', 'click'], 'tests': ['test_alpha', 'smoke', 'mcp_conformance']}}
        self.assertEqual(verify.problems(root, features), ['test_beta: no feature lists this suite'])

    def test_suites_counts_mcp_conformance_and_smoke_even_with_no_file(self):
        root = self.build(['open'], ['test_alpha'])
        self.assertEqual(verify.suites(root), {'test_alpha', 'mcp_conformance', 'smoke'})

    def test_an_unknown_feature_is_named_on_stderr_and_returns_64(self):
        features = json.loads((REPO / 'tests' / 'features.json').read_text())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = verify.main(['no-such-feature'])
        self.assertEqual(code, 64)
        self.assertEqual(err.getvalue(), f'no feature named no-such-feature; one of: {", ".join(features)}\n')

    def test_lanes_run_at_once_only_when_every_feature_named_allows_it(self):
        for features, lanes in ((["the repo's own gates"], '4'), (["the repo's own gates", 'the README'], '1')):
            with mock.patch.object(verify.os, 'execvp'), mock.patch.dict(verify.os.environ):
                verify.os.environ.pop('UMBRA_LANES', None)
                verify.main(features)
                self.assertEqual(verify.os.environ['UMBRA_LANES'], lanes, features)

    def test_the_real_repository_verifies_clean(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = verify.main([])
        self.assertEqual(code, 0, err.getvalue() + out.getvalue())
        self.assertIn('0 problems', err.getvalue())


if __name__ == '__main__':
    unittest.main()