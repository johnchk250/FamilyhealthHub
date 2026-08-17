from __future__ import annotations

import unittest

from lifecycle import ACTION, CONDITION, MEDICATION, TEST, LifecycleError


class StateMachineTests(unittest.TestCase):
    def test_action_legal_and_illegal_transitions(self):
        self.assertEqual(ACTION.validate_transition('open', 'done'), ('open', 'done'))
        self.assertEqual(ACTION.validate_transition('done', 'open'), ('done', 'open'))
        with self.assertRaises(LifecycleError):
            ACTION.validate_transition('done', 'scheduled')

    def test_medication_transitions_and_legacy_aliases(self):
        self.assertEqual(MEDICATION.normalize('stopped'), 'discontinued')
        self.assertEqual(MEDICATION.normalize('stopped_or_paused'), 'on_hold')
        self.assertEqual(MEDICATION.validate_transition('active', 'on_hold'), ('active', 'on_hold'))
        with self.assertRaises(LifecycleError):
            MEDICATION.validate_transition('completed', 'on_hold')

    def test_test_lifecycle_allows_forward_skip_but_not_reopen_completed(self):
        self.assertEqual(TEST.validate_transition('ordered', 'completed'), ('ordered', 'completed'))
        self.assertEqual(TEST.validate_transition('scheduled', 'sample_collected'), ('scheduled', 'sample_collected'))
        with self.assertRaises(LifecycleError):
            TEST.validate_transition('completed', 'ordered')

    def test_condition_canonical_states_and_legacy_read_aliases(self):
        self.assertEqual(CONDITION.normalize('historical'), 'resolved')
        self.assertEqual(CONDITION.normalize('reported'), 'active')
        self.assertEqual(CONDITION.validate_transition('resolved', 'recurrence'), ('resolved', 'recurrence'))
        with self.assertRaises(LifecycleError):
            CONDITION.validate_transition('ruled_out', 'resolved')


if __name__ == '__main__':
    unittest.main()
