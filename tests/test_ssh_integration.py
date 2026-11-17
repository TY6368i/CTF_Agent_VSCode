"""Opt-in isolated Linux loopback SSH test; never contacts the configured Kali VM.

JEV_TEST_LOCAL_SSH=1 python3 -m unittest discover -s tests -p test_ssh_integration.py -v
Requires Linux, ssh/sshd/ssh-keygen and root for the private test sshd instance.
Keys and config exist only inside TemporaryDirectory and are removed afterward.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from desktop_agent.budget import RunBudget
from desktop_agent.guest_agent import GuestAgent
from desktop_agent.settings import DEFAULTS
from desktop_agent.ssh_transport import SSHTransport


@unittest.skipUnless(os.environ.get('JEV_TEST_LOCAL_SSH') == '1' and sys.platform.startswith('linux'),
                     'opt-in isolated Linux SSH integration')
class LocalSSHIntegration(unittest.TestCase):
    def test_real_transport_loop_and_host_key_rejection(self):
        self.assertEqual(os.geteuid(), 0, 'Run the optional fixture as root in a test container.')
        sshd = shutil.which('sshd') or '/usr/sbin/sshd'
        Path('/run/sshd').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='jev-ssh-fixture-') as folder:
            root = Path(folder)
            root.chmod(0o700)
            for name in ('host', 'client', 'other-host'):
                subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(root / name)],
                               check=True, capture_output=True)
            auth = root / 'authorized_keys'
            auth.write_bytes((root / 'client.pub').read_bytes())
            auth.chmod(0o600)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            config = root / 'sshd_config'
            config.write_text('\n'.join([
                'ListenAddress 127.0.0.1', 'Port ' + str(port), 'HostKey ' + str(root / 'host'),
                'PidFile ' + str(root / 'sshd.pid'), 'AuthorizedKeysFile ' + str(auth),
                'PasswordAuthentication no', 'KbdInteractiveAuthentication no',
                'PermitRootLogin prohibit-password', 'UsePAM no', 'StrictModes yes',
                'AllowUsers root', 'AllowTcpForwarding no', 'X11Forwarding no']) + '\n', encoding='utf-8')
            (root / '.ssh').mkdir()
            known = root / '.ssh/known_hosts'
            known.write_text('[127.0.0.1]:' + str(port) + ' ' +
                             (root / 'host.pub').read_text(), encoding='utf-8')
            settings = dict(DEFAULTS, kali_ssh_host='127.0.0.1', kali_ssh_user='root',
                            kali_ssh_port=port, kali_ssh_key=str(root / 'client'))
            transport = SSHTransport(settings)
            budget = RunBudget(seconds=30)
            with (root / 'sshd.log').open('wb') as log:
                server = subprocess.Popen([sshd, '-D', '-e', '-f', str(config)], stdout=log, stderr=log)
                try:
                    transport.wait_ready(budget, seconds=5)
                    with patch('desktop_agent.ssh_transport.Path.home', return_value=root):
                        probe = transport.probe(root / 'probe', budget)
                        self.assertEqual(probe['user'], 'root')
                        work = root / '한글 작업'
                        work.mkdir()

                        class Planner:
                            def request_json(self, prompt, schema, folder, stop):
                                r = json.loads((folder / 'request.json').read_text(encoding='utf-8'))
                                n = len(r['history'])
                                args = (['python3', '-c', 'import sys;print(sys.argv[1])', '안녕 & $(touch NEVER)']
                                        if n == 0 else ['pwd'])
                                return dict(schema='kali-command-plan/v1', session_id=r['session_id'],
                                    request_id=r['request_id'], status='done' if n == 2 else 'run',
                                    reason='실제 SSH 출력 확인', argv=[] if n == 2 else args,
                                    cwd='' if n == 2 else str(work), timeout_seconds=1 if n == 2 else 5,
                                    evidence=[x['id'] for x in r['history']] if n == 2 else [])

                        result = GuestAgent(transport, Planner(), budget, root / 'run', settings).run('test')
                        self.assertEqual(result['status'], 'completed')
                        state = json.loads((root / 'run/guest-session.json').read_text(encoding='utf-8'))
                        self.assertEqual(state['history'][0]['stdout'].strip(), '안녕 & $(touch NEVER)')
                        self.assertEqual(state['history'][1]['stdout'].strip(), str(work))
                        self.assertFalse((work / 'NEVER').exists())
                        known.write_text('[127.0.0.1]:' + str(port) + ' ' +
                                         (root / 'other-host.pub').read_text(), encoding='utf-8')
                        with self.assertRaisesRegex(RuntimeError, 'SSH 응답'):
                            transport.probe(root / 'wrong-host-key', budget)
                except Exception as exc:
                    log.flush()
                    self.fail(str(exc) + '\nTest sshd: ' + (root / 'sshd.log').read_text())
                finally:
                    server.terminate()
                    server.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
