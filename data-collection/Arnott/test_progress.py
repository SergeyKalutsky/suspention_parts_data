import unittest

from unittest.mock import Mock

from main import merge_progress, search_result


class ProgressTests(unittest.TestCase):
    def test_wait_for_every_article_number(self):
        driver = Mock()
        row = Mock()
        driver.find_elements.return_value = [row]
        number = Mock(text=" ")
        row.find_elements.side_effect = lambda by, selector: (
            [number] if "articleNo" in selector else [Mock(text="Valve")])
        self.assertFalse(search_result(driver, ("css selector", ".ag-row")))
        number.text = "VB-3491"
        self.assertEqual(search_result(driver, ("css selector", ".ag-row"))[0]["article"], "VB-3491")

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
