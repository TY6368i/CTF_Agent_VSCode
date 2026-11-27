import tempfile
import unittest
import base64
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from dashboard import app as api
from dashboard.dreamhack_import import ImportRequest, instance_label, save_import
from desktop_agent.dashboard_bridge import DashboardRecorder


class DashboardIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db = api.DB
        api.DB = Path(self.temp.name) / 'dashboard.sqlite3'
        api.init_db()

    def tearDown(self):
        api.DB = self.old_db
        self.temp.cleanup()

    def test_followed_worker_stays_visible_among_newer_manual_runs(self):
        recorder = DashboardRecorder('Local check', 'misc', 'local', 20, run_id='journal-id')
        with api.connect() as con:
            con.executemany("""INSERT INTO runs
                (id,title,category,target,started_at,time_limit_seconds,source)
                VALUES(?, 'Manual', 'misc', 'local', ?, 1200, 'manual')""",
                [(str(i), 4_000_000_000 + i) for i in range(101)])
        self.assertEqual([r['id'] for r in api.runs() if r['source'] == 'agent'], ['journal-id'])
        self.assertEqual(api.create_run(api.RunCreate(title='New note'))['source'], 'manual')
        self.assertEqual(api.run_details(api.demo()['run_id'])['source'], 'demo')
        self.assertEqual(api.run_details(recorder.run_id)['time_limit_seconds'], 20)

    def test_worker_can_publish_final_timeout_after_deadline(self):
        recorder = DashboardRecorder('Expired', 'misc', 'local', 1)
        with api.connect() as con:
            con.execute('UPDATE runs SET started_at=0 WHERE id=?', (recorder.run_id,))
        recorder.finish({'status':'timeout', 'reason':'deadline reached'})
        run = api.run_details(recorder.run_id)
        self.assertEqual(run['state'], 'timed_out')
        self.assertEqual(run['events'][-1]['reason'], 'deadline reached')

    def test_ctf_run_with_zero_deadline_accepts_later_events(self):
        recorder = DashboardRecorder('Long CTF', 'pwn', 'authorized-lab', 0)
        with api.connect() as con:
            con.execute('UPDATE runs SET started_at=0 WHERE id=?', (recorder.run_id,))
        result = api.record_event(recorder.run_id, api.EventCreate(
            kind='analysis', status='running', step='계속 분석', environment='codex'))
        self.assertEqual(result['state'], 'running')
        self.assertEqual(api.run_details(recorder.run_id)['time_limit_seconds'], 0)

    def test_knowledge_worker_events_reach_session_history(self):
        recorder = DashboardRecorder('Reference search', 'misc', 'local', 1200)
        recorder.emit('result', 'success', '공개 자료 검색', 'knowledge', output='테스트 자료')
        recorder.emit('error', 'blocked', '공개 자료 검색', 'knowledge', reason='응답 시간 초과')
        result, error = api.run_details(recorder.run_id)['events']
        self.assertEqual((result['environment'], result['output']), ('knowledge', '테스트 자료'))
        self.assertEqual((error['environment'], error['reason']), ('knowledge', '응답 시간 초과'))

    def test_actual_event_evidence_stays_candidate_until_checker(self):
        recorder = DashboardRecorder('Sample Web', 'web', 'authorized-lab', 1200)
        recorder.emit('command', 'running', 'kali', 'kali', command='file sample')
        recorder.emit('result', 'success', 'kali', 'kali', evidence_id='command-1',
                      command='file sample', output='FLAG{sample}', exit_code=0,
                      duration_seconds=.2)
        with patch.object(api, 'save_candidate', wraps=api.save_candidate) as save:
            recorder.candidate('FLAG{sample}', ['command-1'])
            self.assertEqual(api.run_details(recorder.run_id)['state'],
                             'awaiting_verification')
            recorder.finish({'status': 'completed', 'reason': 'Observed candidate',
                             'answer_candidate': 'FLAG{sample}', 'evidence': ['command-1']})
            self.assertEqual(save.call_count, 1)
        run = api.run_details(recorder.run_id)
        self.assertEqual(run['verdict'], 'candidate')
        self.assertEqual(run['state'], 'completed')
        self.assertIsNone(run['verification_source'])
        notes = api.search_knowledge('Sample', 'web')
        self.assertTrue(notes)
        self.assertIn('Flag 후보: "FLAG{sample}"', notes[0]['content'])
        self.assertIn('플랫폼 검증: 미확인', notes[0]['content'])
        self.assertIn('후보 출력 근거:', notes[0]['content'])

    def test_finish_auto_records_observed_candidate_and_source(self):
        recorder = DashboardRecorder('Pwn run', 'pwn', 'authorized-lab', 0)
        recorder.emit('decision', 'success', 'Codex 계획', 'codex',
                      reason='원격 출력에서 결과를 확인한다')
        event_id = recorder.emit('result', 'success', 'terminal1 · command', 'kali',
                                 evidence_id='action-1',
                                 command='python3 solve.py --token private123',
                                 output='MARKER\nDH{current-run}\nBearer private456\n')
        recorder.finish({'status': 'completed', 'reason': '원격 출력에서 후보 확인',
                         'answer_candidate': 'DH{current-run}', 'evidence': ['action-1'],
                         'platform_verified': False})
        run = api.run_details(recorder.run_id)
        self.assertEqual((run['candidate'], run['verdict'], run['state']),
                         ('DH{current-run}', 'candidate', 'completed'))
        self.assertIsNone(run['verification_source'])
        content = api.search_knowledge('Pwn run', 'pwn')[0]['content']
        self.assertIn('Flag 후보: "DH{current-run}"', content)
        self.assertIn(f'이벤트 {event_id}', content)
        self.assertIn('kali/python3', content)
        self.assertIn('원격 출력에서 결과를 확인한다', content)
        self.assertIn('플랫폼 검증: 미확인', content)
        self.assertNotIn('private123', content)
        self.assertNotIn('private456', content)

    def test_finish_does_not_record_candidate_absent_from_evidence(self):
        recorder = DashboardRecorder('Unproven flag', 'pwn', 'authorized-lab', 0)
        recorder.emit('result', 'success', 'terminal1 · command', 'kali',
                      evidence_id='action-1', command='python3 solve.py',
                      output='MARKER only')
        recorder.finish({'status': 'completed', 'reason': 'No platform acceptance',
                         'answer_candidate': 'DH{guessed}', 'evidence': ['action-1']})
        run = api.run_details(recorder.run_id)
        self.assertIsNone(run['candidate'])
        self.assertEqual(run['verdict'], 'none')
        self.assertIn('Flag 후보: 기록 없음',
                      api.search_knowledge('Unproven flag', 'pwn')[0]['content'])

    def test_failed_command_records_error_without_success_claim(self):
        recorder = DashboardRecorder('Failed Rev token=private123', 'rev', 'authorized-lab', 1200)
        recorder.emit('result', 'failed', 'kali', 'kali', command='file missing --password private456',
                      stderr='DH{private789} No such file', exit_code=1,
                      reason='Bearer private000', error_type='execution_failed')
        recorder.finish({'status': 'error', 'reason': 'Command failed'})
        recorder.finish({'status': 'error', 'reason': 'Command failed'})
        run = api.run_details(recorder.run_id)
        self.assertEqual(run['state'], 'error')
        self.assertEqual(run['verdict'], 'none')
        self.assertIn('No such file', run['events'][0]['stderr'])
        self.assertEqual(len([e for e in run['events'] if e['step'] == '최종 보고']), 1)
        notes = api.search_knowledge('Failed', 'rev')
        self.assertEqual(len(notes), 1)
        note = notes[0]
        self.assertEqual(note['source_run_id'], recorder.run_id)
        self.assertIn('partial error', note['tags'])
        self.assertIn('풀이 미완료', note['content'])
        self.assertIn('execution_failed', note['content'])
        for secret in ('private123', 'private456', 'private789', 'private000'):
            self.assertNotIn(secret, note['title'] + note['content'])

    def test_incomplete_knowledge_is_unique_per_run_and_old_schema_migrates(self):
        legacy = Path(self.temp.name) / 'legacy.sqlite3'
        with closing(sqlite3.connect(legacy)) as con:
            con.execute('CREATE TABLE knowledge (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                        'title TEXT NOT NULL, category TEXT NOT NULL, tags TEXT NOT NULL, '
                        'content TEXT NOT NULL, created_at REAL NOT NULL)')
            con.execute("INSERT INTO knowledge(title,category,tags,content,created_at) "
                        "VALUES('old', 'misc', '', 'old text', 0)")
            con.commit()
        api.DB = legacy
        api.init_db()
        recorder = DashboardRecorder('Paused Pwn', 'pwn', 'authorized-lab', 0,
                                     run_id='partial-run-id')
        recorder.emit('command', 'running', 'terminal2 · command', 'kali',
                      command='python3 -c dangerous-args')
        recorder.emit('error', 'blocked', '실행 오류', 'kali',
                      error_type='negative_observation', exit_code=1)
        recorder.finish({'status': 'paused', 'reason': 'No verified flag'})
        item = api.KnowledgeCreate(title='duplicate', category='pwn', content='duplicate')
        self.assertEqual(api.add_run_knowledge(recorder.run_id, item)['id'],
                         api.search_knowledge('Paused', 'pwn')[0]['id'])
        with api.connect() as con:
            self.assertIn('source_run_id', {r['name'] for r in con.execute('PRAGMA table_info(knowledge)')})
            self.assertEqual(con.execute('SELECT count(*) FROM knowledge WHERE source_run_id=?',
                                         (recorder.run_id,)).fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT content FROM knowledge WHERE title='old'").fetchone()[0],
                             'old text')

    def test_partial_knowledge_keeps_searchable_hypothesis_without_secrets(self):
        recorder = DashboardRecorder('MTaquitous pwn', 'pwn', 'authorized-lab', 0)
        recorder.emit('decision', 'success', '가설 선택', 'codex',
                      reason=('link then delete leaves a dangling pointer; test stale edit on '
                              'host3.dreamhack.games:10686 with token=private123'))
        recorder.emit('command', 'running', '로컬 시험', 'kali',
                      command='python3 -c SECRET_COMMAND')
        recorder.emit('error', 'blocked', '실패 관찰', 'kali',
                      reason='MTE tag mismatch after stale edit; password=private456 DH{private789}',
                      stderr='Authorization: Bearer private000',
                      error_type='negative_observation')
        recorder.finish({'status': 'paused', 'reason': 'No flag'})
        note = api.search_knowledge('dangling', 'pwn')[0]
        self.assertIn('dangling pointer', note['content'])
        self.assertIn('MTE tag mismatch', note['content'])
        self.assertIn('미검증 관찰', note['content'])
        for secret in ('host3.dreamhack.games', '10686', 'private123', 'private456',
                       'private789', 'private000', 'SECRET_COMMAND'):
            self.assertNotIn(secret, note['content'])

    def test_pasted_connection_is_metadata_and_must_agree(self):
        copied = ('**Host: host1.example.invalid**\n**Port: 12345/tcp → 8080/tcp**\n'
                  'nc host1.example.invalid 12345\n'
                  '[http://host1.example.invalid:12345/](http://host1.example.invalid:12345/)')
        self.assertEqual(instance_label(copied), ('host1.example.invalid:12345', '외부 12345/tcp → 내부 8080/tcp'))
        with self.assertRaisesRegex(ValueError, '포트 값이 서로 다릅니다'):
            instance_label(copied + '\nnc host1.example.invalid 23456')
        with self.assertRaisesRegex(ValueError, '서로 다른 Host'):
            instance_label(copied + '\nnc host2.example.invalid 12345')
        with self.assertRaisesRegex(ValueError, '65535'):
            instance_label('Host: host1.example.invalid\nPort: 65536/tcp')
        with self.assertRaisesRegex(ValueError, '외부 포트가 없습니다'):
            instance_label('Host: host1.example.invalid')
        with self.assertRaisesRegex(ValueError, '호스트 이름'):
            instance_label('broken_name.example.invalid:12345')

    def test_import_response_reports_stored_instance_metadata(self):
        item = ImportRequest(title='Sample', category='misc', connection_text=(
            'Host: NODE-17.LABS.EXAMPLE.INVALID\nPort: 26041/tcp → 8080/tcp'))
        saved = save_import(item, api.connect, api.DB.parent / 'dreamhack_imports')
        run = api.run_details(saved['id'])
        self.assertEqual(saved['target'], 'node-17.labs.example.invalid:26041')
        self.assertEqual(saved['target'], run['target'])
        self.assertEqual(saved['port_mapping'], '외부 26041/tcp → 내부 8080/tcp')

    def test_import_records_only_byte_backed_candidates(self):
        item = ImportRequest(title='Offline sample', category='misc', filename='sample.txt',
            description='DH{description}', data_b64=base64.b64encode(b'A DH{one} B DH{two}').decode())
        result = save_import(item, api.connect, api.DB.parent / 'dreamhack_imports')
        run = api.run_details(result['id'])
        self.assertEqual(run['source'], 'attachment')
        self.assertEqual(run['verdict'], 'multiple_candidates')
        self.assertIsNone(run['candidate'])
        evidence = next(e for e in run['events'] if e['kind'] == 'verification')
        file_event = next(e for e in run['events'] if e['step'] == '첨부 파일 관찰')
        self.assertIn(f"이벤트 #{file_event['id']}, byte 2", evidence['output'])
        self.assertNotIn('DH{description}', evidence['output'])
        with self.assertRaises(api.HTTPException) as ctx:
            api.verify_run(run['id'], api.Verification(passed=True, source='test', evidence='test'))
        self.assertEqual(ctx.exception.status_code, 409)
        with self.assertRaises(ValueError):
            save_import(item.model_copy(update={'data_b64':'@@'}), api.connect,
                        api.DB.parent / 'dreamhack_imports')
        self.assertEqual(len(api.runs()), 1)

    def test_import_preserves_exact_upload_and_detects_tampering(self):
        payload = b'\x00\x01\xff\noriginal ZIP-like bytes, not a reconstruction\x00'
        item = ImportRequest(title='Byte check', category='pwn',
                             connection_text='nc host3.dreamhack.games 17677',
                             filename='challenge.bin',
                             data_b64=base64.b64encode(payload).decode())
        saved = save_import(item, api.connect, api.DB.parent / 'dreamhack_imports')
        artifact = api.resolve_import_artifact(saved['id'])
        self.assertEqual(Path(artifact['path']).read_bytes(), payload)
        self.assertEqual(artifact['sha256'], hashlib.sha256(payload).hexdigest())
        self.assertEqual(artifact['target'], 'host3.dreamhack.games:17677')
        Path(artifact['path']).write_bytes(payload[:-1] + b'X')
        with self.assertRaisesRegex(ValueError, '내용이 변경'):
            api.resolve_import_artifact(saved['id'])

    def test_start_import_queues_bound_goal_and_rejects_other_target(self):
        payload = b'challenge data'
        item = ImportRequest(title='Current target', category='pwn',
                             connection_text='nc host3.dreamhack.games 17677',
                             filename='challenge.bin',
                             data_b64=base64.b64encode(payload).decode())
        saved = save_import(item, api.connect, api.DB.parent / 'dreamhack_imports')
        calls = []
        with patch.object(api, 'control_handler', lambda action, argument: calls.append((action, argument))), \
                patch.dict(api.control_state, {'busy': False}):
            goal = '/드림핵 host3.dreamhack.games:17677 Current target pwn flag 파일을 찾아줘'
            result = api.control(api.ControlRequest(action='start_import',
                                                     goal=goal, import_id=saved['id']),
                                 api.CONTROL_TOKEN)
            self.assertEqual(result, {'queued': True})
            self.assertEqual(calls, [('start_import', {'goal': goal, 'import_id': saved['id']})])
            for bad_goal in ('/드림핵 host3.dreamhack.games:17678 Current target flag 파일',
                             '/드림핵 host4.dreamhack.games:17677 Current target flag 파일',
                             '/드림핵 host3.dreamhack.games:1767x Current target flag 파일'):
                with self.assertRaises(api.HTTPException) as error:
                    api.control(api.ControlRequest(action='start_import',
                                                   goal=bad_goal, import_id=saved['id']),
                                api.CONTROL_TOKEN)
                self.assertEqual(error.exception.status_code, 422)
            self.assertEqual(len(calls), 1)
        with self.assertRaises(Exception):
            api.ControlRequest.model_validate({'action':'start_import','goal':goal,
                                               'import_id':saved['id'], 'path':'C:/other/file'})


if __name__ == '__main__':
    unittest.main()
