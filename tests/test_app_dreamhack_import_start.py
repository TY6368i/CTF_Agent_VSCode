"""The browser import control passes exact uploaded material into the desktop CTF runner."""

import base64
import io
import math
import time
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class AppDreamhackImportStartTests(unittest.TestCase):
    def test_browser_import_file_reaches_ctf_agent(self):
        import app
        from dashboard import app as dashboard
        from dashboard.dreamhack_import import ImportRequest

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('README.txt', 'synthetic challenge material')
        source = buffer.getvalue()

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_file = root / 'stale.txt'
            old_file.write_text('unrelated', encoding='utf-8')
            captured = []

            class FakeTransport:
                def __init__(self, settings):
                    pass

                def probe(self, folder, stop):
                    return {'user': 'kali', 'home': '/home/kali', 'system': 'Linux'}

            class FakeAgent:
                def __init__(self, target, problem, planner, settings, budget,
                             folder, log, **kwargs):
                    selection = Path(kwargs['attachment_root'])
                    captured.append((target, problem, selection.name,
                                     selection.read_bytes(), math.isinf(budget.remaining())))

                def run(self):
                    return {'status': 'needs_user', 'reason': 'synthetic planner stop'}

            with (patch.object(app, 'DATA', root),
                  patch.object(dashboard, 'DB', root / 'dashboard.sqlite3'),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'SSHTransport', FakeTransport),
                  patch.object(app, 'CtfAgent', FakeAgent),
                  patch.object(app, 'discover_apps', return_value=[])):
                dashboard.init_db()
                item = ImportRequest(
                    title='Example', category='pwn',
                    connection_text='nc host3.dreamhack.games 12345',
                    filename='challenge.zip',
                    data_b64=base64.b64encode(source).decode('ascii'))
                imported = dashboard.save_import(
                    item, dashboard.connect, dashboard.DB.parent / 'dreamhack_imports')
                ui = app.App()
                ui.withdraw()
                try:
                    ui._attach_path(old_file)
                    command = '/드림핵 host3.dreamhack.games:12345 Example pwn flag'
                    with (patch.object(dashboard, 'control_handler',
                                       lambda action, payload: ui.dashboard_controls.put((action, payload))),
                          patch.dict(dashboard.control_state, busy=False)):
                        response = dashboard.control(dashboard.ControlRequest(
                            action='start_import', goal=command,
                            import_id=imported['id']), dashboard.CONTROL_TOKEN)
                        self.assertTrue(response['queued'])
                        deadline = time.monotonic() + 10
                        while time.monotonic() < deadline:
                            ui.update()
                            if captured and not ui.busy:
                                break
                            time.sleep(.02)
                    self.assertEqual(len(captured), 1)
                    self.assertEqual(captured[0], (
                        'host3.dreamhack.games:12345', 'Example pwn flag',
                        'challenge.zip', source, True))
                    self.assertNotEqual(ui.selected_folder, str(old_file))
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
