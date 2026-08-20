import unittest

from services.person_summary import build_person_summary
from tests.support import memory_db


class PersonSummaryTests(unittest.TestCase):
    def test_active_correction_and_current_conditions_drive_summary(self):
        c = memory_db()
        self.addCleanup(c.close)
        c.execute("INSERT INTO persons(id,name) VALUES(1,'Momotaz Begum')")
        c.execute("CREATE TABLE clinical_corrections (id INTEGER PRIMARY KEY, person_id INTEGER, corrected_assertion TEXT, status TEXT, updated_at TEXT)")
        c.execute(
            "INSERT INTO conditions(person_id,name,status,verification) VALUES(1,'Hypertension','ruled_out','summary_derived')"
        )
        c.execute(
            "INSERT INTO conditions(person_id,name,status,verification) VALUES(1,'Bronchial asthma','reported','documented')"
        )
        c.execute(
            "INSERT INTO clinical_corrections(person_id,corrected_assertion,status,updated_at) VALUES(1,'No history of hypertension','active','2026-08-17')"
        )
        c.commit()

        summary = build_person_summary(c, 1, fallback="stale overview")

        self.assertIn("No history of hypertension", summary)
        self.assertIn("Bronchial asthma", summary)
        self.assertNotIn("Current structured history includes Hypertension", summary)
        self.assertNotIn("stale overview", summary)

    def test_fallback_is_used_when_no_current_structured_data_exists(self):
        c = memory_db()
        self.addCleanup(c.close)
        c.execute("INSERT INTO persons(id,name) VALUES(1,'Empty Person')")
        c.commit()
        self.assertEqual(build_person_summary(c, 1, fallback="profile text"), "profile text")


if __name__ == "__main__":
    unittest.main()
