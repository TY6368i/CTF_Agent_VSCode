"""Prompt ordering and input delivery for the persistent SSH terminal."""

import queue
import threading
import unittest
from unittest.mock import Mock

from desktop_agent.interactive_ssh import Terminal


class TerminalPromptTests(unittest.TestCase):
    def terminal(self, state='ready'):
        terminal = Terminal.__new__(Terminal)
        terminal.stop = threading.Event()
        terminal.name = 'terminal1'
        terminal.process = Mock()
        terminal.process.poll.return_value = None
        terminal.chunks = queue.Queue()
        terminal.overflow = threading.Event()
        terminal.dropped_bytes = 0
        terminal._reported_dropped_bytes = 0
        terminal._reader_scan_tail = b''
        terminal._prompt_seen_marker = None
        terminal.marker = Terminal._token()
        terminal.state = state
        return terminal

    def test_new_command_ignores_late_prompt_from_previous_command(self):
        terminal = self.terminal()
        old_marker = terminal.marker
        writes = []

        def write(command):
            writes.append(command)
            terminal.chunks.put((f'\n{old_marker}\n1) add note\n> Index?\n'
                                 f'{terminal.marker}\n').encode())

        terminal._write = write
        result = terminal.command('nc example.invalid 1234', 1, 1, interactive=True)
        self.assertEqual(result['status'], 'ready')
        self.assertIn('Index?', result['output'])
        self.assertNotIn('__IGNITE_END_', result['output'])
        self.assertNotEqual(terminal.marker, old_marker)
        self.assertTrue(writes[0].endswith('; nc example.invalid 1234\n'))
        self.assertNotIn('printf', writes[0])

    def test_input_is_not_written_when_prompt_arrived_during_planning(self):
        terminal = self.terminal('running')
        terminal.chunks.put(('\n' + terminal.marker + '\n').encode())
        writes = []
        terminal._write = writes.append
        result = terminal.send('1', 1, 1)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['reason'], 'prompt_before_input')
        self.assertIs(result['sent'], False)
        self.assertEqual(writes, [])

    def test_stale_prompt_alone_cannot_complete_new_menu_command(self):
        terminal = self.terminal()
        old_marker = terminal.marker

        def write(_command):
            terminal.chunks.put((f'\n{old_marker}\n1) add note\n> Index?').encode())

        terminal._write = write
        result = terminal.command('nc example.invalid 1234', .2, .05, interactive=True)
        self.assertEqual(result['status'], 'running')
        self.assertIn('Index?', result['output'])
        self.assertNotIn('__IGNITE_END_', result['output'])

    def test_running_program_receives_one_line_after_preflight(self):
        terminal = self.terminal('running')
        writes = []

        def write(value):
            writes.append(value)
            terminal.chunks.put((f'received:1\n{terminal.marker}\n').encode())

        terminal._write = write
        result = terminal.send('1', 1, 1)
        self.assertEqual(result['status'], 'ready')
        self.assertIs(result['sent'], True)
        self.assertEqual(result['output'], 'received:1')
        self.assertEqual(writes, ['1\n'])

    def test_late_menu_output_is_observed_before_any_input(self):
        terminal = self.terminal('running')
        terminal.chunks.put(b'Index?')
        writes = []
        terminal._write = writes.append
        result = terminal.send('1', 1, 1)
        self.assertEqual(result['status'], 'running')
        self.assertEqual(result['reason'], 'output_before_input')
        self.assertEqual(result['output'], 'Index?')
        self.assertIs(result['sent'], False)
        self.assertEqual(writes, [])

    def test_long_output_keeps_head_tail_and_prompt_state(self):
        terminal = self.terminal()

        def write(_command):
            terminal.chunks.put((b'BEGIN\n' + b'X' * 30000 + b'\nEND\n' +
                                 terminal.marker.encode() + b'\n'))

        terminal._write = write
        result = terminal.command('local analysis', 1, 1)
        self.assertEqual(result['status'], 'ready')
        self.assertTrue(result['truncated'])
        self.assertGreater(result['total_bytes'], 30000)
        self.assertTrue(result['output'].startswith('BEGIN'))
        self.assertIn('END', result['output'])
        self.assertIn('bytes omitted', result['output'])
        self.assertLess(len(result['output']), 24500)

    def test_full_queue_keeps_draining_and_marks_lost_output(self):
        terminal = self.terminal('running')
        terminal.chunks = queue.Queue(maxsize=2)
        terminal._queue_latest(b'old-1\n')
        terminal._queue_latest(b'old-2\n')
        terminal._queue_latest(b'new\n' + terminal.marker.encode() + b'\n')
        self.assertEqual(terminal.dropped_bytes, len(b'old-1\n'))
        result = terminal._collect(terminal.marker, 1, 1)
        self.assertEqual(result['status'], 'ready')
        self.assertTrue(result['truncated'])
        self.assertIn('new', result['output'])
        self.assertNotIn('old-1', result['output'])
        self.assertIn('실제 출력 시작이 아닐 수 있음', result['output'])

    def test_long_running_output_can_be_waited_without_restarting_command(self):
        terminal = self.terminal()
        writes = []

        def write(command):
            writes.append(command)
            terminal.chunks.put(b'RUNNING\n' + b'Z' * 30000)

        terminal._write = write
        first = terminal.command('long local command', .2, .05)
        self.assertEqual(first['status'], 'running')
        self.assertTrue(first['truncated'])
        self.assertEqual(len(writes), 1)
        terminal.chunks.put(('\n' + terminal.marker + '\n').encode())
        second = terminal.wait(1, .05)
        self.assertEqual(second['status'], 'ready')
        self.assertEqual(len(writes), 1)

    def test_reader_prompt_observation_survives_queue_drop(self):
        terminal = self.terminal('running')
        terminal.dropped_bytes = 500000
        terminal._prompt_seen_marker = terminal.marker
        terminal.chunks.put(b'last retained line\n')
        result = terminal._collect(terminal.marker, .2, .05)
        self.assertEqual(result['status'], 'ready')
        self.assertTrue(result['truncated'])
        self.assertIn('실제 출력 시작이 아닐 수 있음', result['output'])


if __name__ == '__main__':
    unittest.main()
