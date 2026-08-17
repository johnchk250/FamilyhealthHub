from __future__ import annotations

import unittest

from pipeline.normalizer import resolve_patient_id


class PatientAssignmentTests(unittest.TestCase):
    def setUp(self):
        self.people = [
            {'id': 1, 'name': 'Rajia Akter', 'role': 'primary'},
            {'id': 2, 'name': 'Aminul Islam', 'role': 'partner'},
        ]

    def test_exact_person_is_resolved(self):
        self.assertEqual(resolve_patient_id('Aminul Islam', self.people, 1), 2)

    def test_missing_name_in_multi_patient_document_is_not_assigned_to_primary(self):
        self.assertIsNone(resolve_patient_id('', self.people, 1))

    def test_unrecognised_name_in_multi_patient_document_is_not_assigned(self):
        self.assertIsNone(resolve_patient_id('Unknown Patient', self.people, 1))

    def test_unique_partial_match_is_allowed(self):
        self.assertEqual(resolve_patient_id('Rajia', self.people, 1), 1)

    def test_single_patient_document_can_fall_back_to_primary(self):
        one = [{'id': 7, 'name': 'Momotaz Begum', 'role': 'primary'}]
        self.assertEqual(resolve_patient_id(None, one, 7), 7)
        self.assertEqual(resolve_patient_id('unreadable', one, 7), 7)

    def test_unicode_names_are_preserved(self):
        people = [{'id': 3, 'name': 'রাজিয়া আক্তার', 'role': 'primary'}, {'id': 4, 'name': 'আমিনুল ইসলাম', 'role': 'partner'}]
        self.assertEqual(resolve_patient_id('আমিনুল ইসলাম', people, 3), 4)


if __name__ == '__main__':
    unittest.main()
