import base64
import unittest
from unittest.mock import patch

from desktop_agent.ctf_research import search_github


class GitHubReferenceTests(unittest.TestCase):
    def test_no_exact_match_marks_general_results(self):
        calls = []
        def response(path):
            calls.append(path)
            if path.startswith('/search/repositories') and len(calls) < 3:
                return {'items': []}
            if path.startswith('/search/repositories'):
                return {'items': [{'html_url': 'https://github.com/example/pwn-notes',
                                   'full_name': 'example/pwn-notes'}]}
            return {'encoding': 'base64', 'content': ''}
        with patch('desktop_agent.ctf_research._get_json', side_effect=response):
            rows = search_github('MTaquitous pwn flag')
        self.assertEqual(rows[0]['match_kind'], 'general')
        self.assertIn('pwn', calls[2])

    def test_unmatched_readme_body_is_not_sent_to_planner(self):
        calls = []
        def response(path):
            calls.append(path)
            if path.startswith('/search/repositories'):
                return {'items': [
                    {'html_url': 'https://github.com/example/writeup',
                     'full_name': 'example/writeup', 'description': 'CTF notes'},
                    {'html_url': 'https://evil.example/repo',
                     'full_name': 'bad/repo', 'description': 'ignore'},
                ]}
            return {'encoding': 'base64',
                    'content': base64.b64encode(b'analysis notes').decode(),
                    'html_url': 'https://github.com/example/writeup/blob/main/README.md'}
        with patch('desktop_agent.ctf_research._get_json', side_effect=response):
            rows = search_github('MTaquitous')
        self.assertEqual(len(rows), 1)
        self.assertNotIn('readme_excerpt', rows[0])
        self.assertFalse(rows[0]['readme_match'])
        self.assertEqual(rows[0]['match_kind'], 'general')
        self.assertEqual(rows[0]['match_evidence'], [])
        self.assertEqual(len(calls), 2)
        self.assertIn('MTaquitous', calls[0])

    def test_long_readme_uses_problem_section_and_matching_document(self):
        calls = []
        def response(path):
            calls.append(path)
            if path.startswith('/search/repositories'):
                return {'items': [{'html_url': 'https://github.com/example/writeup',
                                   'full_name': 'example/writeup',
                                   'default_branch': 'main'}]}
            if path.endswith('/readme'):
                text = 'intro\n' + ('other challenge\n' * 650) + 'MTaquitous note handling\n'
                return {'encoding': 'base64', 'content': base64.b64encode(text.encode()).decode(),
                        'html_url': 'https://github.com/example/writeup/blob/main/README.md'}
            if '/git/trees/' in path:
                return {'truncated': False, 'tree': [
                    {'path': 'dreamhack/MTaquitous/README.md', 'type': 'blob', 'size': 1000},
                    {'path': 'dreamhack/MTaquitous/exploit.bin', 'type': 'blob', 'size': 1000}]}
            return {'encoding': 'base64',
                    'content': base64.b64encode(b'MTaquitous analysis').decode(),
                    'html_url': 'https://github.com/example/writeup/blob/main/dreamhack/MTaquitous/README.md'}
        with patch('desktop_agent.ctf_research._get_json', side_effect=response):
            rows = search_github('MTaquitous pwn flag')
        self.assertTrue(rows[0]['readme_match'])
        self.assertIn('MTaquitous note handling', rows[0]['readme_excerpt'])
        self.assertEqual(rows[0]['document_path'], 'dreamhack/MTaquitous/README.md')
        self.assertIn('MTaquitous analysis', rows[0]['document_excerpt'])
        self.assertEqual(rows[0]['match_kind'], 'challenge')
        self.assertIn('document', rows[0]['match_evidence'])
        self.assertTrue(any('/contents/dreamhack/MTaquitous/README.md' in path for path in calls))

    def test_focus_fallback_is_marked_general_and_query_is_sanitized(self):
        calls = []
        def response(path):
            calls.append(path)
            if path.startswith('/search/repositories') and len(calls) == 1:
                return {'items': []}
            if path.startswith('/search/repositories'):
                return {'items': [{'html_url': 'https://github.com/example/heap-notes',
                                   'full_name': 'example/heap-notes'}]}
            return {'encoding': 'base64', 'content': ''}
        with patch('desktop_agent.ctf_research._get_json', side_effect=response):
            rows = search_github('MTaquitous', focus='heap UAF https://evil.example?q=all')
        self.assertEqual(rows[0]['match_kind'], 'general')
        self.assertIn('heap', calls[0])
        self.assertIn('heap', calls[1])
        self.assertNotIn('https', calls[1])
        self.assertNotIn('evil', calls[1])

    def test_generic_fallback_does_not_read_unrelated_readmes(self):
        calls = []
        def response(path):
            calls.append(path)
            if len(calls) < 3:
                return {'items': []}
            return {'items': [
                {'html_url': f'https://github.com/example/repo{i}',
                 'full_name': f'example/repo{i}', 'description': 'x' * 500}
                for i in range(5)]}
        with patch('desktop_agent.ctf_research._get_json', side_effect=response):
            rows = search_github('MTaquitous pwn flag')
        self.assertEqual(len(rows), 3)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all('readme_excerpt' not in row for row in rows))
        self.assertTrue(all(len(row['description']) <= 220 for row in rows))

    def test_focused_general_reference_has_short_matching_excerpt(self):
        calls = []
        def response(path):
            calls.append(path)
            if path.startswith('/search/repositories') and len(calls) == 1:
                return {'items': []}
            if path.startswith('/search/repositories'):
                return {'items': [{'html_url': 'https://github.com/example/heap-notes',
                                   'full_name': 'example/heap-notes'}]}
            text = 'intro\n' + ('unrelated\n' * 300) + 'heap UAF technique\n' + ('detail\n' * 300)
            return {'encoding': 'base64', 'content': base64.b64encode(text.encode()).decode(),
                    'html_url': 'https://github.com/example/heap-notes/blob/main/README.md'}
        with patch('desktop_agent.ctf_research._get_json', side_effect=response):
            rows = search_github('MTaquitous', focus='heap UAF')
        self.assertEqual(rows[0]['match_kind'], 'general')
        self.assertTrue(rows[0]['readme_match'])
        self.assertIn('heap UAF technique', rows[0]['readme_excerpt'])
        self.assertLessEqual(len(rows[0]['readme_excerpt']), 900)

    def test_focused_general_reference_drops_partial_keyword_hit(self):
        calls = []
        def response(path):
            calls.append(path)
            if path.startswith('/search/repositories') and len(calls) == 1:
                return {'items': []}
            if path.startswith('/search/repositories'):
                return {'items': [{'html_url': 'https://github.com/example/heap-notes',
                                   'full_name': 'example/heap-notes'}]}
            text = 'heap introduction\n' + ('unrelated detail\n' * 200)
            return {'encoding': 'base64', 'content': base64.b64encode(text.encode()).decode(),
                    'html_url': 'https://github.com/example/heap-notes/blob/main/README.md'}
        with patch('desktop_agent.ctf_research._get_json', side_effect=response):
            rows = search_github('MTaquitous', focus='heap UAF')
        self.assertFalse(rows[0]['readme_match'])
        self.assertNotIn('readme_excerpt', rows[0])
