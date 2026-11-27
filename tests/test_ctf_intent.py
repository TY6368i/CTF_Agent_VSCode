import unittest
import tempfile
from pathlib import Path

from desktop_agent.ctf_intent import natural_ctf_target
from desktop_agent.dashboard_bridge import infer_category


class NaturalCtfTargetTests(unittest.TestCase):
    def test_user_message_with_current_dreamhack_endpoint(self):
        self.assertEqual(natural_ctf_target(
            'MTaquitous Pwn 문제를 풀어줘 http://host9.dreamhack.games:31567/'),
            ('dreamhack', 'host9.dreamhack.games:31567',
             'MTaquitous Pwn 문제를 풀어줘 http://host9.dreamhack.games:31567/'))

    def test_copied_host_and_external_port_block(self):
        self.assertEqual(natural_ctf_target(
            'flag를 찾아줘\nHost: host3.dreamhack.games\nPort: 11872/tcp → 8080/tcp'),
            ('dreamhack', 'host3.dreamhack.games:11872',
             'flag를 찾아줘 Host: host3.dreamhack.games Port: 11872/tcp → 8080/tcp'))

    def test_conflicting_or_incomplete_target_does_not_route(self):
        with self.assertRaises(ValueError):
            natural_ctf_target('Dreamhack host3.dreamhack.games 문제를 풀어줘')
        with self.assertRaises(ValueError):
            natural_ctf_target('host3.dreamhack.games:11872 host4.dreamhack.games:11872 flag')

    def test_tryhackme_requires_ctf_cue(self):
        self.assertEqual(natural_ctf_target('CTF 10.10.12.34 user flag 찾아줘'),
                         ('tryhackme', '10.10.12.34', 'CTF 10.10.12.34 user flag 찾아줘'))
        self.assertIsNone(natural_ctf_target('메모장에 10.10.12.34 입력해 줘'))

    def test_general_folder_goal_does_not_invent_target(self):
        self.assertIsNone(natural_ctf_target('첨부한 파일의 취약점을 분석해 줘'))

    def test_single_file_category_does_not_scan_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'challenge.elf'
            file.write_bytes(b'\x7fELF')
            (Path(tmp) / 'unrelated.html').write_text('other', encoding='utf-8')
            self.assertEqual(infer_category(file, '분석해 줘'), 'pwn')


if __name__ == '__main__':
    unittest.main()
