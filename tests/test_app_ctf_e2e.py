"""One user-facing CTF path with a fake planner and terminal, but real journals."""

import json
import math
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4


class AppCtfEndToEndTests(unittest.TestCase):
    def test_dreamhack_message_records_observed_candidate_and_knowledge(self):
        import app
        from dashboard import app as dashboard

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            terminal_commands = []
            class FakeTerminal:
                def __init__(self):
                    self.state = 'not_started'

                def command(self, command, wait_seconds, idle_seconds, interactive=False):
                    self.state = 'ready'
                    terminal_commands.append(command)
                    return {'status': 'ready', 'reason': 'marker',
                            'output': 'DH{synthetic_live_result}'}

                def close(self):
                    self.state = 'closed'

            class FakeTerminals:
                def __init__(self):
                    self.items = {}

                def status(self):
                    return {name: self.items[name].state if name in self.items else 'not_started'
                            for name in ('terminal1', 'terminal2')}

                def get(self, name):
                    self.items.setdefault(name, FakeTerminal())
                    return self.items[name]

                def close(self):
                    for terminal in self.items.values():
                        terminal.close()

            class FakeTransport:
                def __init__(self, settings):
                    pass

                def probe(self, folder, stop):
                    return {'user': 'kali', 'home': '/home/kali',
                            'system': 'Linux'}

            real_agent = app.CtfAgent
            calls = []
            thread = str(uuid4())

            class ConfiguredCtfAgent(real_agent):
                def __init__(self, *args, **kwargs):
                    calls.append((args[0], args[1], math.isinf(args[4].remaining())))
                    super().__init__(*args, terminal_factory=FakeTerminals,
                                     probe_tools=False, research=lambda problem: [],
                                     **kwargs)

            def fake_chat(_planner, prompt, schema, folder, stop, *, thread_id=None,
                          images=()):
                request = json.loads((folder / 'request.json').read_text(encoding='utf-8'))
                rows = request['history']
                common = {'schema': 'ctf-plan/v1',
                          'session_id': request['session_id'],
                          'request_id': request['request_id'],
                          'reason': 'Observed terminal output',
                          'wait_seconds': 5, 'idle_seconds': 2}
                if not rows:
                    self.assertIsNone(thread_id)
                    plan = {**common, 'action': 'command', 'terminal': 'terminal1',
                            'command': 'nc host3.dreamhack.games 12345',
                            'input': '', 'answer': '', 'evidence': []}
                else:
                    self.assertEqual(thread_id, thread)
                    self.assertIn('DH{synthetic_live_result}', rows[-1]['result']['output'])
                    plan = {**common, 'action': 'done', 'terminal': '', 'command': '',
                            'input': '', 'answer': 'DH{synthetic_live_result}',
                            'evidence': [rows[-1]['id']]}
                return plan, thread

            with (patch.object(app, 'DATA', root),
                  patch.object(dashboard, 'DB', root / 'dashboard.sqlite3'),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose',
                               return_value={'version': 'fake'}),
                  patch.object(app.CodexPlanner, 'request_chat', fake_chat),
                  patch.object(app, 'SSHTransport', FakeTransport),
                  patch.object(app, 'discover_apps', return_value=[]),
                  patch.object(app, 'CtfAgent', ConfiguredCtfAgent)):
                dashboard.init_db()
                ui = app.App()
                ui.withdraw()
                try:
                    ui._composer_set('/드림핵 host3.dreamhack.games:12345 Example pwn flag')
                    ui.submit()
                    deadline = time.monotonic() + 10
                    while ui.busy and time.monotonic() < deadline:
                        ui.update()
                        time.sleep(.02)
                    self.assertFalse(ui.busy)
                    run_folder = next((root / 'runs').iterdir())
                    result = json.loads((run_folder / 'result.json').read_text(encoding='utf-8'))
                    self.assertEqual(result['status'], 'completed', result)
                    self.assertEqual(result['answer_candidate'], 'DH{synthetic_live_result}')
                    self.assertFalse(result['platform_verified'])
                    self.assertEqual(calls, [('host3.dreamhack.games:12345',
                                              'Example pwn flag', True)])
                    self.assertEqual(terminal_commands,
                                     ['nc host3.dreamhack.games 12345'])
                    run = dashboard.run_details(run_folder.name)
                    self.assertEqual((run['state'], run['verdict'], run['candidate']),
                                     ('completed', 'candidate', 'DH{synthetic_live_result}'))
                    self.assertIsNone(run['verification_source'])
                    with dashboard.connect() as con:
                        note = con.execute('SELECT content FROM knowledge WHERE source_run_id=?',
                                           (run_folder.name,)).fetchone()
                    self.assertIn('DH{synthetic_live_result}', note['content'])
                finally:
                    ui.close()
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        try:
                            ui.update()
                            if not ui.winfo_exists():
                                break
                        except app.tk.TclError:
                            break
                        time.sleep(.02)


if __name__ == '__main__':
    unittest.main()
