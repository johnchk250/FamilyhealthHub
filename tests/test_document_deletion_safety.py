from __future__ import annotations

import unittest

from services.documents import canonical_exclusively_sourced_by_document
from support import memory_db


class DocumentDeletionSafetyTests(unittest.TestCase):
    def setUp(self):
        self.c = memory_db()
        self.c.execute("CREATE TABLE extraction_proposals (id INTEGER PRIMARY KEY, document_id INTEGER, status TEXT, canonical_entity_type TEXT, canonical_entity_id INTEGER)")
        self.c.execute("INSERT INTO persons(id,name) VALUES(1,'Person')")
        self.c.execute("INSERT INTO documents(id,title) VALUES(10,'Order'),(11,'Result')")

    def tearDown(self):
        self.c.close()

    def test_record_exclusive_to_document_can_be_removed(self):
        self.c.execute("INSERT INTO conditions(id,person_id,name,source_document_id) VALUES(7,1,'Example',10)")
        row = dict(self.c.execute("SELECT * FROM conditions WHERE id=7").fetchone())
        self.assertTrue(canonical_exclusively_sourced_by_document(self.c, 'condition', 7, row, 10))

    def test_accepted_reference_from_another_document_prevents_deletion(self):
        self.c.execute("INSERT INTO conditions(id,person_id,name,source_document_id) VALUES(7,1,'Example',10)")
        self.c.execute("INSERT INTO extraction_proposals(document_id,status,canonical_entity_type,canonical_entity_id) VALUES(11,'accepted','condition',7)")
        row = dict(self.c.execute("SELECT * FROM conditions WHERE id=7").fetchone())
        self.assertFalse(canonical_exclusively_sourced_by_document(self.c, 'condition', 7, row, 10))

    def test_test_result_document_prevents_deleting_shared_order(self):
        self.c.execute("""INSERT INTO tests(id,person_id,name,status,source_document_id,order_source_document_id,result_source_document_id)
                          VALUES(9,1,'TSH','completed',10,10,11)""")
        row = dict(self.c.execute("SELECT * FROM tests WHERE id=9").fetchone())
        self.assertFalse(canonical_exclusively_sourced_by_document(self.c, 'test', 9, row, 10))
        self.assertFalse(canonical_exclusively_sourced_by_document(self.c, 'test', 9, row, 11))

    def test_shared_action_source_prevents_deleting_live_intent(self):
        self.c.execute("INSERT INTO actions(id,person_id,title,source_document_id,provenance) VALUES(8,1,'Follow up',10,'document_extracted')")
        self.c.execute("INSERT INTO action_sources(action_id,document_id) VALUES(8,10),(8,11)")
        row = dict(self.c.execute("SELECT * FROM actions WHERE id=8").fetchone())
        self.assertFalse(canonical_exclusively_sourced_by_document(self.c, 'action', 8, row, 10))

    def test_later_user_evidence_prevents_document_cleanup_from_deleting_record(self):
        self.c.execute("CREATE TABLE record_evidence (id INTEGER PRIMARY KEY,entity_type TEXT,entity_id INTEGER,source_document_id INTEGER)")
        self.c.execute("INSERT INTO conditions(id,person_id,name,source_document_id) VALUES(12,1,'Pneumonia',10)")
        self.c.execute("INSERT INTO record_evidence(entity_type,entity_id,source_document_id) VALUES('condition',12,NULL)")
        row = dict(self.c.execute("SELECT * FROM conditions WHERE id=12").fetchone())
        self.assertFalse(canonical_exclusively_sourced_by_document(self.c, 'condition', 12, row, 10))


    def test_voided_historical_record_survives_source_document_cleanup(self):
        self.c.execute("CREATE TABLE record_states (id INTEGER PRIMARY KEY,entity_type TEXT,entity_id INTEGER,state TEXT)")
        self.c.execute("INSERT INTO conditions(id,person_id,name,source_document_id) VALUES(15,1,'Incorrect diagnosis',10)")
        self.c.execute("INSERT INTO record_states(entity_type,entity_id,state) VALUES('condition',15,'voided')")
        row = dict(self.c.execute("SELECT * FROM conditions WHERE id=15").fetchone())
        self.assertFalse(canonical_exclusively_sourced_by_document(self.c, 'condition', 15, row, 10))

    def test_relation_graph_prevents_document_cleanup_from_deleting_reclassified_history(self):
        self.c.execute("CREATE TABLE record_relations (id INTEGER PRIMARY KEY,source_entity_type TEXT,source_entity_id INTEGER,target_entity_type TEXT,target_entity_id INTEGER)")
        self.c.execute("INSERT INTO actions(id,person_id,title,source_document_id,provenance) VALUES(13,1,'GeneXpert',10,'document_extracted')")
        self.c.execute("INSERT INTO tests(id,person_id,name,status,source_document_id) VALUES(14,1,'GeneXpert','cancelled',10)")
        self.c.execute("INSERT INTO record_relations(source_entity_type,source_entity_id,target_entity_type,target_entity_id) VALUES('action',13,'test',14)")
        row = dict(self.c.execute("SELECT * FROM actions WHERE id=13").fetchone())
        self.assertFalse(canonical_exclusively_sourced_by_document(self.c, 'action', 13, row, 10))


if __name__ == '__main__':
    unittest.main()
