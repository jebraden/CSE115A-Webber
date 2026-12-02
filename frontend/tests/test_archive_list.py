import unittest

from frontend.src.archive_list.service import MockSnapshotService


class ServiceTests(unittest.TestCase):
    def test_blank_returns_all_newest_first(self):
        results = MockSnapshotService().search_snapshots("  ")
        self.assertEqual([s.id for s in results], ["demo-004", "demo-003", "demo-002", "demo-001"])

    def test_partial_case_insensitive_match_keeps_url_history(self):
        results = MockSnapshotService().search_snapshots("  UCSC.EDU ")
        self.assertEqual([s.id for s in results], ["demo-003", "demo-001"])

    def test_no_match_and_empty_collection(self):
        self.assertEqual(MockSnapshotService().search_snapshots("missing.invalid"), [])
        self.assertEqual(MockSnapshotService([]).search_snapshots(""), [])


if __name__ == "__main__":
    unittest.main()
