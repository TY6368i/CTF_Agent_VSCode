import copy
import tempfile
import unittest
from unittest.mock import Mock
from pathlib import Path
from desktop_agent.protocol import validate_reply,write_json,dump,new_id
from desktop_agent.engine import Agent,candidates_for,verified

class Stop:
    def __init__(self):self.flag=False
    def is_set(self):return self.flag
    def wait(self,n):return self.flag
    def set(self):self.flag=True

def step(action='type_text',value='안녕',check='input_equals'):
    return {'id':'step1','instruction':'수행','action':action,
        'target':{'text':'','role':'Edit','source':'any','window_title':''},'value':value,
        'expected':{'kind':check,'value':value}}

def observation(value='',message=False):
    rows=[{'id':'edit','name':value,'role':'Edit','source':'uia','rect':[100,500,400,600],
           'enabled':True,'editable':True,'value':value}]
    if message:rows.append({'id':'msg','name':'안녕','role':'OCRWord','source':'ocr',
        'rect':[200,300,230,320],'editable':False,'value':None,'in_input':False})
    return {'snapshot_id':new_id(),'window':{'hwnd':1,'title':'나와의 채팅'},'elements':rows,'ocr_ok':True}

class Desktop:
    def __init__(self,fail=False,verify_send=True):self.value='';self.message=False;self.calls=[];self.fail=fail;self.verify_send=verify_send
    def observe(self,step,stop):return observation(self.value,self.message)
    def execute(self,candidate,plan,stop):
        self.calls.append(candidate['action'])
        if self.fail:raise RuntimeError('injected input failure')
        if candidate['action']=='type_text':self.value=candidate['value']
        elif candidate['action']=='press_key':self.value='';self.message=self.verify_send

class Planner:
    def __init__(self,steps=None):self.calls=0;self.steps=steps or [step(),step('press_key','ENTER','message_sent')]
    def ask(self,prompt,request,folder,stop):
        self.calls+=1
        steps=copy.deepcopy(self.steps)
        for i,s in enumerate(steps):s['id']=str(i)
        if len(steps)>1:steps[-1]['expected']['value']='안녕'
        response={'schema':'desktop-plan/v2','session_id':request['session_id'],'request_id':request['request_id'],
                  'status':'plan','reason':'test','steps':steps}
        if '전체 목표' in request['reason']:
            response['status']='done';response['steps']=[]
        path=Path(folder)/'response.json';write_json(path,response);return path

class Jev:
    def __init__(self,choice=None):self.choice=choice;self.calls=0
    def choose(self,goal,step,obs,candidates):self.calls+=1;return self.choice or candidates[0]['id'],.99

class AgentTests(unittest.TestCase):
    def test_observed_windows_actions_hide_typed_value_and_survive_sink_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            observer = Mock()
            def fail_on_attempt(kind, *args, **details):
                if kind == 'command': raise OSError('storage offline')
            observer.emit.side_effect = fail_on_attempt
            desktop = Desktop()
            agent = Agent(desktop, Jev(), Planner(), Stop(), Path(tmp)/'session',
                          lambda s: None, ['KakaoTalk.exe'], observer=observer)
            with self.assertLogs('desktop_agent.step_observer', level='WARNING'):
                result = agent.run('안녕')
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(desktop.calls, ['type_text', 'press_key'])
            self.assertNotIn('안녕', str(observer.mock_calls))
            self.assertIn(('result','success','press_key','windows'),
                          [call.args for call in observer.emit.call_args_list])

    def setup_agent(self,folder,desktop=None,jev=None,planner=None,stop=None):
        self.desktop=desktop or Desktop();self.jev=jev or Jev();self.planner=planner or Planner();self.stop=stop or Stop()
        return Agent(self.desktop,self.jev,self.planner,self.stop,Path(folder)/'session',lambda s:None,['KakaoTalk.exe'])
    def test_goal_to_gpt_file_to_jev_to_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent=self.setup_agent(tmp);result=agent.run('나한테 안녕이라고 보내줘')
            self.assertEqual(result['status'],'completed');self.assertEqual(self.desktop.calls,['type_text','press_key'])
            self.assertEqual(self.planner.calls,2);self.assertEqual(len(list(Path(tmp).rglob('accepted.json'))),2)
    def test_uncertain_send_does_not_replan_or_repeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent=self.setup_agent(tmp,desktop=Desktop(verify_send=False));result=agent.run('안녕 보내줘')
            self.assertEqual(result['status'],'needs_user');self.assertEqual(self.desktop.calls.count('press_key'),1)
            self.assertEqual(self.planner.calls,1);self.assertTrue(agent.pending['effect'])
    def test_exception_keeps_pending_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent=self.setup_agent(tmp,desktop=Desktop(fail=True));result=agent.run('입력')
            self.assertEqual(result['status'],'error');self.assertTrue(agent.pending['effect'])
            self.assertIn('attempted',agent.journal.read_text(encoding='utf-8'))
    def test_unsupported_early_done_is_not_success(self):
        class EarlyDone:
            def ask(self,prompt,request,folder,stop):
                path=Path(folder)/'response.json'
                write_json(path,{'schema':'desktop-plan/v2','session_id':request['session_id'],
                    'request_id':request['request_id'],'status':'done','reason':'done','steps':[]})
                return path
        with tempfile.TemporaryDirectory() as tmp:
            result=self.setup_agent(tmp,planner=EarlyDone()).run('아직 하지 않은 작업')
            self.assertEqual(result['status'],'needs_user');self.assertEqual(self.desktop.calls,[])

    def test_same_journal_cannot_restart_as_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent=self.setup_agent(tmp);agent.run('입력')
            with self.assertRaises(ValueError):self.setup_agent(tmp)
    def test_fake_jev_unknown_id_never_executes(self):
        with tempfile.TemporaryDirectory() as tmp:
            result=self.setup_agent(tmp,jev=Jev('forged')).run('입력')
            self.assertEqual(result['status'],'error');self.assertEqual(self.desktop.calls,[])
    def test_stop_after_model_response(self):
        stop=Stop();jev=Jev()
        def choose(*args):stop.set();return 'a0',.99
        jev.choose=choose
        with tempfile.TemporaryDirectory() as tmp:
            result=self.setup_agent(tmp,jev=jev,stop=stop).run('입력')
            self.assertEqual(result['status'],'stopped');self.assertEqual(self.desktop.calls,[])
    def test_gpt_replanning_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            result=self.setup_agent(tmp,jev=Jev('ask_gpt')).run('입력')
            self.assertEqual(result['status'],'error');self.assertEqual(self.planner.calls,5);self.assertEqual(self.desktop.calls,[])
    def test_nonempty_input_never_offered(self):
        self.assertEqual(candidates_for(step(),observation('기존 초안')),[])
    def test_deduplicate_observation_ids_and_backends(self):
        obs=observation();row=copy.deepcopy(obs['elements'][0]);row['id']='other';row['source']='win32';obs['elements'].append(row)
        self.assertEqual(len(candidates_for(step(),obs)),1)
    def test_existing_text_not_enough_for_enter_success(self):
        s=step('press_key','ENTER','text_present');s['expected']['value']='안녕'
        obs=observation('',True)
        self.assertFalse(verified(s,obs,copy.deepcopy(obs),{}))
    def test_wrong_editor_does_not_validate_input(self):
        before=observation();after=observation('안녕');after['elements'][0]['rect']=[0,0,100,100]
        self.assertFalse(verified(step(),before,after,{'element':before['elements'][0]}))
    def test_ocr_failure_cannot_prove_delivery(self):
        before=observation('안녕');after=observation('',True);after['ocr_ok']=False
        s=step('press_key','ENTER','message_sent');s['expected']['value']='안녕'
        self.assertFalse(verified(s,before,after,{}))
    def test_protocol_stale_id_and_code_rejected(self):
        request={'session_id':'s','request_id':'r'}
        reply={'schema':'desktop-plan/v2','session_id':'s','request_id':'old','status':'plan','reason':'','steps':[step()]}
        with self.assertRaises(ValueError):validate_reply(dump(reply),request)
        reply['request_id']='r';reply['steps'][0]['action']='shell'
        with self.assertRaises(ValueError):validate_reply(dump(reply),request)
    def test_protocol_duplicate_keys_and_enter_check(self):
        with self.assertRaises(ValueError):validate_reply('{"schema":"x","schema":"y"}',{})
        request={'session_id':'s','request_id':'r'}
        reply={'schema':'desktop-plan/v2','session_id':'s','request_id':'r','status':'plan','reason':'','steps':[step('press_key','ENTER','screen_changed')]}
        with self.assertRaises(ValueError):validate_reply(dump(reply),request)

if __name__=='__main__':unittest.main()
