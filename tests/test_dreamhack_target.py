import unittest

from desktop_agent.dreamhack_target import parse_target


class DreamhackTargetTests(unittest.TestCase):
    def test_accepts_current_instance_in_supported_copy_formats(self):
        copied = ('**Host: HOST3.DREAMHACK.GAMES**\n'
                  '**Port: 21860/tcp → 8080/tcp**\n'
                  'nc host3.dreamhack.games 21860\n'
                  'http://host3.dreamhack.games:21860/')
        self.assertEqual(parse_target(copied), 'host3.dreamhack.games:21860')
        self.assertEqual(parse_target(' host9.dreamhack.games:31567 '),
                         'host9.dreamhack.games:31567')
        self.assertEqual(parse_target('https://host2.dreamhack.games:4443/'),
                         'host2.dreamhack.games:4443')
        self.assertEqual(parse_target('host3.dreamhack.games:21860에서 이어서 해'),
                         'host3.dreamhack.games:21860')
        self.assertEqual(parse_target('host3.dreamhack.games 23078'),
                         'host3.dreamhack.games:23078')

    def test_rejects_ambiguity_and_unobserved_destinations(self):
        cases = (
            'Host: host3.dreamhack.games\nPort: 21860\nnc host4.dreamhack.games 21860',
            'Host: host3.dreamhack.games\nPort: 21860\nnc host3.dreamhack.games 21861',
            'Host: example.com\nPort: 21860\nhttp://host3.dreamhack.games:21860/',
            'host3.dreamhack.games:21860\nHost: host3..dreamhack.games',
            'Host: host3.dreamhack.games\nPort: 65536',
            'Host: host3.dreamhack.games\nPort: 21860oops',
            'Host: host3.dreamhack.games',
        )
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_target(value)


if __name__ == '__main__':
    unittest.main()
