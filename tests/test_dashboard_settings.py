import tempfile
import unittest
from pathlib import Path

from desktop_agent.protocol import write_json
from desktop_agent.settings import load_settings, save_dashboard_settings


class DashboardSettingsTests(unittest.TestCase):
    def test_port_web_target_and_time_save_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = save_dashboard_settings(tmp, 'kali@172.30.1.33', '2222',
                                            'https://example.org/', '10')
            self.assertEqual(saved['kali_ssh_port'], 2222)
            self.assertEqual(saved['kali_ssh_host'], '172.30.1.33')
            self.assertEqual(saved['web_target_url'], 'https://example.org')
            self.assertEqual(saved['max_seconds'], 600)
            self.assertEqual(load_settings(tmp), saved)

    def test_invalid_control_does_not_partially_update_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            before = save_dashboard_settings(tmp, 'kali@172.30.1.33', '22',
                                             'https://example.org', '20')
            for port, url, minutes in (
                ('0', 'https://example.org', '10'),
                ('2222', 'https://user:pass@example.org', '10'),
                ('2222', 'https://example.org', '25'),
            ):
                with self.assertRaises(ValueError):
                    save_dashboard_settings(tmp, 'kali@172.30.1.33', port, url, minutes)
                self.assertEqual(load_settings(tmp), before)
            with self.assertRaises(ValueError):
                save_dashboard_settings(tmp, 'kali@', '2222', 'https://example.org', '10')
            self.assertEqual(load_settings(tmp), before)

    def test_invalid_stored_web_target_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            settings['web_target_url'] = 'http://example.org'
            write_json(Path(tmp) / 'settings.json', settings)
            with self.assertRaises(ValueError):
                load_settings(tmp)

    def test_daybreak_checkbox_persists_and_legacy_caller_preserves_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            enabled = save_dashboard_settings(tmp, '', '22', '', '20', daybreak=True)
            self.assertIs(enabled['codex_daybreak'], True)
            self.assertIs(load_settings(tmp)['codex_daybreak'], True)
            legacy = save_dashboard_settings(tmp, '', '22', '', '10')
            self.assertIs(legacy['codex_daybreak'], True)
            disabled = save_dashboard_settings(tmp, '', '22', '', '10', daybreak=False)
            self.assertIs(disabled['codex_daybreak'], False)
            with self.assertRaises(ValueError):
                save_dashboard_settings(tmp, '', '22', '', '10', daybreak='true')
            self.assertIs(load_settings(tmp)['codex_daybreak'], False)
