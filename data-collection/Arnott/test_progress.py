import unittest

from main import merge_progress


class ProgressTests(unittest.TestCase):
    def test_merge_legacy_checkpoints_once(self):
        current = {"completed": ["B", "C"], "pending": None, "unfinished": []}
        archive = {"completed": ["A", "B"]}
        merged = merge_progress(current, archive)
        self.assertEqual(merged["completed"], ["A", "B", "C"])
        self.assertEqual(merge_progress(merged, archive), merged)
        self.assertEqual(current["completed"], ["B", "C"])

    def test_preserve_local_results_and_retry_incomplete_searches(self):
        current = {"completed": ["A"], "pending": "B", "unfinished": ["C"],
                   "articles_by_oem": {"A": ["new"]}}
        archive = {"completed": list("ABCDEF"), "pending": "D", "unfinished": ["E"],
                   "articles_by_oem": {"A": ["old"], "F": ["VB-3491", "VB-3832"]}}
        merged = merge_progress(current, archive)
        self.assertEqual(merged["completed"], ["A", "F"])
        self.assertEqual(merged["pending"], "B")
        self.assertEqual(merged["unfinished"], ["C"])
        self.assertEqual(merged["articles_by_oem"], {"A": ["new"], "F": ["VB-3491", "VB-3832"]})
