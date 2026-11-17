import unittest

from desktop_agent.goal_spec import verified_output_candidates


class GoalSpecTests(unittest.TestCase):
    def test_one_flag_goal_uses_actual_cited_output(self):
        history = [{'id': 'a', 'result': {'output': 'flag{observed}'}}]
        self.assertTrue(verified_output_candidates(('flag',),
            {'flag': 'flag{observed}'}, ['a'], history))
        self.assertFalse(verified_output_candidates(('flag',),
            {'flag': 'flag{invented}'}, ['a'], history))

    def test_two_flags_require_distinct_values_and_enough_evidence(self):
        history = [{'id': 'a', 'result': {'output': 'userflag'}},
                   {'id': 'b', 'result': {'output': 'rootflag'}}]
        self.assertTrue(verified_output_candidates(('user', 'root'),
            {'user': 'userflag', 'root': 'rootflag'}, ['a', 'b'], history,
            min_evidence=2))
        self.assertFalse(verified_output_candidates(('user', 'root'),
            {'user': 'userflag', 'root': 'rootflag'}, ['a'], history,
            min_evidence=2))
        self.assertFalse(verified_output_candidates(('user', 'root'),
            {'user': 'userflag', 'root': 'userflag'}, ['a', 'b'], history,
            min_evidence=2))

    def test_malformed_evidence_never_counts_as_completion(self):
        history = [{'id': 'a', 'result': {'output': 'flag{ok}'}}]
        for evidence in (['a', 'a'], ['missing'], [None]):
            self.assertFalse(verified_output_candidates(('flag',),
                {'flag': 'flag{ok}'}, evidence, history))
