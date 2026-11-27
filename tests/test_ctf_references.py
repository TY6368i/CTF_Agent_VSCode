"""Explicit CTF reference documents remain bounded and separate from target proof."""

import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from desktop_agent.ctf_references import MAX_REFERENCE_TEXT, prepare_references
from desktop_agent.ctf_agent import CtfAgent, load_previous_session
from desktop_agent.protocol import write_json


def sample_pdf(path, pages=12):
    writer = PdfWriter()
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                             NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    font_ref = writer._add_object(font)
    for number in range(1, pages + 1):
        page = writer.add_blank_page(width=400, height=400)
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font_ref})})
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 12 Tf 20 20 Td (Page {number} reference) Tj ET'.encode())
        page[NameObject('/Contents')] = writer._add_object(stream)
    with path.open('wb') as output:
        writer.write(output)


class CtfReferenceTests(unittest.TestCase):
    def test_gui_keeps_challenge_folder_and_reference_file_together(self):
        import app

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            challenge = root / 'challenge'
            challenge.mkdir()
            reference = root / 'writeup.txt'
            reference.write_text('Reference only', encoding='utf-8')
            captured = {}

            class FakeCtfAgent:
                def __init__(self, target, problem, planner, settings, budget,
                             folder, log, **kwargs):
                    captured.update(kwargs)

                def run(self):
                    return {'status': 'needs_user', 'reason': '모의 종료'}

            with (patch.object(app, 'DATA', root),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'SSHTransport') as transport,
                  patch.object(app, 'CtfAgent', FakeCtfAgent),
                  patch.object(app, 'DashboardRecorder') as dashboard,
                  patch.object(app, 'discover_apps', return_value=[])):
                transport.return_value.probe.return_value = {
                    'user': 'kali', 'home': '/home/kali', 'system': 'Linux'}
                dashboard.return_value.knowledge.return_value = []
                ui = app.App()
                ui.withdraw()
                ui._attach_path(challenge)
                ui._attach_reference(reference)
                ui._composer_set('/드림핵 host3.dreamhack.games:23078 test problem')
                ui.submit()
                until = time.monotonic() + 5
                while ui.busy and time.monotonic() < until:
                    ui.update()
                    time.sleep(.02)
                self.assertFalse(ui.busy)
                self.assertEqual(captured['attachment_root'], str(challenge.resolve()))
                self.assertEqual(captured['reference_paths'], (str(reference.resolve()),))
                ui.close()
                until = time.monotonic() + 5
                while time.monotonic() < until:
                    try:
                        ui.update()
                        if not ui.winfo_exists():
                            break
                    except app.tk.TclError:
                        break
                    time.sleep(.02)

    def test_dashboard_reference_picker_routes_to_desktop(self):
        from dashboard import app as dashboard

        handler = []
        with patch.object(dashboard, 'control_handler', lambda action, goal: handler.append((action, goal))):
            response = dashboard.control(
                dashboard.ControlRequest(action='select_reference'), dashboard.CONTROL_TOKEN)
        self.assertEqual(response, {'queued': True})
        self.assertEqual(handler, [('select_reference', '')])

    def test_pdf_includes_later_pages_without_uploading_or_expanding_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            document = root / 'writeup.pdf'
            sample_pdf(document)
            (root / 'unselected.txt').write_text('must not enter context', encoding='utf-8')
            rows = prepare_references([document], Event())
            self.assertEqual(len(rows), 1)
            self.assertIn('Page 12 reference', rows[0]['text'])
            self.assertEqual(rows[0]['pages_included'], 12)
            self.assertNotIn('must not enter context', str(rows))
            self.assertLessEqual(len(rows[0]['text']), MAX_REFERENCE_TEXT)
            self.assertIn('not_current_target_evidence', rows[0]['trust'])

    def test_plain_text_is_bounded_and_duplicate_or_folder_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            document = root / 'notes.md'
            document.write_text('hypothesis\n' * 4000, encoding='utf-8')
            rows = prepare_references([document], Event())
            self.assertEqual(len(rows[0]['text']), MAX_REFERENCE_TEXT)
            self.assertTrue(rows[0]['truncated'])
            with self.assertRaisesRegex(ValueError, '중복'):
                prepare_references([document, document], Event())
            with self.assertRaisesRegex(ValueError, '파일 하나씩'):
                prepare_references([root], Event())

    def test_selected_reference_reaches_plan_and_followup_as_historical_data(self):
        class Planner:
            def request_json(self, prompt, schema, folder, stop, *, images=()):
                import json
                request = json.loads((folder / 'request.json').read_text(encoding='utf-8'))
                self.requests.append(request)
                return {'schema': 'ctf-plan/v1',
                        'session_id': request['session_id'], 'request_id': request['request_id'],
                        'action': 'need_user', 'terminal': '', 'command': '', 'input': '',
                        'answer': '', 'evidence': [], 'reason': '테스트 종료',
                        'wait_seconds': 5, 'idle_seconds': 2}

            def __init__(self):
                self.requests = []

        class Terminals:
            def status(self):
                return {'terminal1': 'not_started', 'terminal2': 'not_started'}

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            writeup = root / 'writeup.txt'
            writeup.write_text('Old Flag: DH{historical_example}\nUAF hypothesis', encoding='utf-8')
            first = root / 'run1'
            planner = Planner()
            result = CtfAgent('host3.dreamhack.games:23078', 'challenge analysis',
                              planner, {}, Event(), first, terminal_factory=Terminals,
                              research=lambda _: [], reference_paths=[writeup],
                              probe_tools=False, target_kind='dreamhack').run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertIn('UAF hypothesis', planner.requests[0]['reference_files'][0]['text'])
            self.assertTrue((first / 'reference-selection.json').is_file())
            write_json(first / 'result.json', result)
            previous = load_previous_session(first)
            self.assertEqual(previous['reference_files'][0]['name'], 'writeup.txt')
            next_planner = Planner()
            CtfAgent('host3.dreamhack.games:23078', 'continue analysis', next_planner,
                     {}, Event(), root / 'run2', terminal_factory=Terminals,
                     research=lambda _: [], previous=previous, probe_tools=False,
                     target_kind='dreamhack').run()
            self.assertEqual(next_planner.requests[0]['reference_files'][0]['trust'],
                             'user_selected_historical_reference_not_current_target_evidence')


if __name__ == '__main__':
    unittest.main()
