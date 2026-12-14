import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import main


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.browser = Mock(current_url=main.SEARCH)
        self.browser.find_elements.return_value = []
        self.catalogue = main.Catalogue(self.browser, "DE")
        sleeper = patch.object(main, "sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_gateway_recovery(self):
        self.browser.execute_script.side_effect = [502, 503, 200]
        self.catalogue.open(main.SEARCH)
        self.assertEqual(self.browser.get.call_count, 3)
        self.sleep.assert_has_calls([call(5), call(15)], any_order=True)

    def test_gateway_exhaustion(self):
        self.browser.execute_script.return_value = 502
        with self.assertRaisesRegex(main.CatalogueError, "502"):
            self.catalogue.open(main.SEARCH)
        self.assertEqual(self.browser.get.call_count, 3)
        self.browser.find_elements.assert_not_called()

    def test_timeout_recovers(self):
        self.browser.get.side_effect = [main.TimeoutException(), None]
        self.browser.execute_script.return_value = 200
        self.catalogue.open(main.SEARCH)
        self.assertEqual(self.browser.get.call_count, 2)

    def run_batch(self, folder, responses):
        inputs = Path(folder) / "inputs.txt"
        inputs.write_text("\n".join(str(i) for i in range(12)))
        argv = ["main.py", "--oems", str(inputs), "--output", folder]
        with patch.object(main.sys, "argv", argv), patch.object(main.webdriver, "Chrome") as chrome:
            chrome.return_value.__enter__.return_value = self.browser
            self.browser.execute_script.side_effect = responses
            self.assertEqual(main.main(), 1)

    def test_access_denial_stops_without_saving(self):
        for status in (401, 403, 429):
            with self.subTest(status=status), TemporaryDirectory() as folder:
                self.browser.reset_mock()
                self.run_batch(folder, [status])
                self.browser.get.assert_called_once()
                self.assertFalse(list(Path(folder).glob("*.json")))

    def test_consecutive_limit_resets_after_success(self):
        with TemporaryDirectory() as folder, patch.object(main.Catalogue, "result_page",
                                                          return_value={"empty": None}):
            self.run_batch(folder, [502] * 12 + [200] + [502] * 15)
            self.assertEqual(self.browser.get.call_count, 28)
            store = main.ArticleStore(Path(folder), market="DE", distinguish_urls=True)
            self.assertTrue(main.completed(main.result_path(Path(folder), "4"), "4", "DE", store))
            self.assertEqual(len(list(Path(folder).glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
