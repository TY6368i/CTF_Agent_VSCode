"""Regression tests for failed launches and retries, without a browser install."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop_agent.web_planner import WebPlanner


class SyncRuntime:
    """Model the live sync event loop that forbids a second start()."""
    def __init__(self):
        self.active = False
        self.callbacks = {}
        self.page = Mock()
        self.page.url = 'https://chatgpt.com/'
        self.page.is_closed.return_value = False
        self.context = Mock()
        self.context.pages = []
        self.context.new_page.return_value = self.page
        self.context.on.side_effect = self.callbacks.__setitem__
        self.driver = Mock()
        self.driver.chromium.launch_persistent_context.return_value = self.context
        self.driver.stop.side_effect = self.stop
        self.manager = Mock()
        self.manager.start.side_effect = self.start
        self.api = types.ModuleType('playwright.sync_api')
        self.api.sync_playwright = Mock(return_value=self.manager)

    def start(self):
        if self.active:
            raise RuntimeError('Playwright Sync API inside the asyncio loop')
        self.active = True
        return self.driver

    def stop(self):
        self.active = False


class BrowserLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runtime = SyncRuntime()
        modules = {'playwright': types.ModuleType('playwright'),
                   'playwright.sync_api': self.runtime.api}
        self.module_patch = patch.dict(sys.modules, modules)
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        self.log = Mock()
        self.bridge = WebPlanner(Path(self.temp.name)/'profile', {}, self.log)

    def test_failed_launch_can_retry_without_nested_sync_loop(self):
        launch = self.runtime.driver.chromium.launch_persistent_context
        launch.side_effect = [RuntimeError('Edge launch failed: original cause'),
                              self.runtime.context]
        with self.assertRaisesRegex(RuntimeError, 'original cause'):
            self.bridge.open()
        self.assertFalse(self.runtime.active)
        self.assertIs(self.bridge.open(), self.runtime.page)
        self.assertEqual(launch.call_count, 2)
        self.bridge.close()

    def test_open_reuses_existing_driver_and_page(self):
        first = self.bridge.open()
        self.assertIs(self.bridge.open(), first)
        self.assertEqual(self.runtime.manager.start.call_count, 1)
        self.assertEqual(self.runtime.page.goto.call_count, 1)
        self.bridge.close()

    def test_context_close_failure_still_stops_driver_and_allows_retry(self):
        self.bridge.open()
        self.runtime.context.close.side_effect = RuntimeError('context disconnected')
        with self.assertRaisesRegex(RuntimeError, 'context disconnected'):
            self.bridge.close()
        self.assertFalse(self.runtime.active)
        self.runtime.context.close.side_effect = None
        self.assertIs(self.bridge.open(), self.runtime.page)
        self.bridge.close()

    def test_manual_browser_close_reuses_driver_when_reopening(self):
        self.bridge.open()
        self.runtime.callbacks['close'](self.runtime.context)
        self.assertIs(self.bridge.open(), self.runtime.page)
        self.assertEqual(self.runtime.manager.start.call_count, 1)
        self.assertEqual(self.runtime.driver.chromium.launch_persistent_context.call_count, 2)
        self.assertEqual(self.runtime.page.goto.call_count, 2)
        self.bridge.close()

    def test_failed_navigation_does_not_reuse_half_initialized_page(self):
        self.runtime.page.goto.side_effect = [RuntimeError('navigation timed out'), None]
        with self.assertRaisesRegex(RuntimeError, 'navigation timed out'):
            self.bridge.open()
        self.assertFalse(self.runtime.active)
        self.assertIs(self.bridge.open(), self.runtime.page)
        self.assertEqual(self.runtime.page.goto.call_count, 2)
        self.bridge.close()

    def test_cleanup_error_does_not_hide_original_open_error(self):
        original = RuntimeError('original navigation error')
        self.runtime.page.goto.side_effect = original
        self.runtime.context.close.side_effect = RuntimeError('cleanup error')
        with self.assertRaises(RuntimeError) as caught:
            self.bridge.open()
        self.assertIs(caught.exception, original)
        self.assertFalse(self.runtime.active)
        self.assertIn('cleanup error', self.log.call_args.args[0])

    def test_close_is_idempotent(self):
        self.bridge.open()
        self.bridge.close()
        self.bridge.close()
        self.runtime.driver.stop.assert_called_once()
        self.runtime.context.close.assert_called_once()

    def test_failed_initialization_does_not_submit_gpt_question(self):
        self.runtime.driver.chromium.launch_persistent_context.side_effect = RuntimeError('launch failed')
        folder = Path(self.temp.name)
        stop = Mock()
        stop.is_set.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'launch failed'):
            self.bridge.ask('prompt', {'session_id': 's', 'request_id': 'r'}, folder, stop)
        self.runtime.page.locator.assert_not_called()
        self.assertFalse((folder/'web_status.json').exists())
        self.assertFalse(self.runtime.active)


if __name__ == '__main__':
    unittest.main()
