"""The game side and the helper app must agree on the words for how a talk changes things."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def constant(path, name):
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError('{} not in {}'.format(name, path.name))


class Words(unittest.TestCase):

    def test_both_sides_use_the_same_words(self):
        game = ROOT / 'src' / 'sim_mind' / 'feelings.py'
        helper = ROOT / 'companion' / 'simmind_companion.py'
        steps = constant(game, 'STEPS')
        self.assertEqual(sorted(steps), sorted(constant(helper, 'CHANGES')))
        self.assertEqual(list(constant(game, 'EMOTIONS')), list(constant(helper, 'FEELINGS')))
        self.assertEqual(steps['same'], 0)
        self.assertTrue(steps['much_worse'] < steps['worse'] < 0 < steps['better'] < steps['much_better'])


if __name__ == '__main__':
    unittest.main()
