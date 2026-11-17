import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from desktop_agent.protocol import dump
from desktop_agent.web_planner import WebPlanner

class Stop:
    def is_set(self):return False

class Clock:
    def __init__(self):self.time=0
    def monotonic(self):return self.time

class Group:
    def __init__(self,items=None):self.items=items or []
    def count(self):return len(self.items)
    def nth(self,i):return self.items[i]
    @property
    def first(self):return self.items[0]
    @property
    def last(self):return self.items[-1]
    def all_inner_texts(self):return [x.inner_text() for x in self.items]

class Text:
    def __init__(self,text):self.text=text
    def inner_text(self):return self.text

class Composer:
    def __init__(self,page):self.page=page;self.text='';self.clicks=0;self.presses=0
    def is_visible(self):return True
    def is_editable(self,timeout=None):return True
    def evaluate(self,code):
        if 'editor_root' in code:
            return {'tag':'div','connected':True,'editor_root':True,'restricted':False}
        return 'div'
    def inner_text(self):return self.text
    def click(self):self.clicks+=1
    def fill(self,text):self.text=text
    def press(self,key):self.presses+=1;self.page.sent=True

class Link:
    def __init__(self,external=False):self.external=external;self.clicks=0
    def inner_text(self):return 'response_r.json'
    def get_attribute(self,name):return 'https://example.com/response.json' if self.external else '/download/response_r.json'
    def click(self):self.clicks+=1

class Message:
    def __init__(self,text,link=None):self.text=text;self.link=link
    def inner_text(self):return self.text
    def locator(self,selector):
        return Group([self.link] if self.link else []) if selector=='a' else Group([Text(self.text)])

class Download:
    def __init__(self,text):self.text=text
    def save_as(self,path):Path(path).write_text(self.text)

class DownloadEvent:
    def __init__(self,text):self.value=Download(text)
    def __enter__(self):return self
    def __exit__(self,*args):pass

class AssistantGroup:
    def __init__(self,page):self.page=page
    def count(self):return int(self.page.sent)
    @property
    def last(self):return self.page.message

class Page:
    url='https://chatgpt.com/'
    def __init__(self,clock,text,link=None,download=None):
        self.clock=clock;self.sent=False;self.editor=Composer(self);self.message=Message(text,link);self.download=download
        self.frames=[self]
    def locator(self,selector):
        if '#prompt-textarea' in selector:return Group([self.editor])
        if selector=='[data-message-author-role="assistant"]':return AssistantGroup(self)
        return Group()
    def wait_for_timeout(self,ms):self.clock.time+=ms/1000
    def expect_download(self,timeout):return DownloadEvent(self.download)

class Tests(unittest.TestCase):
    def response(self,request_id='r'):
        return dump({'schema':'desktop-plan/v2','session_id':'s','request_id':request_id,'status':'need_user','reason':'test','steps':[]})
    def run_bridge(self,tmp,text,link=None,download=None):
        clock=Clock();page=Page(clock,text,link,download)
        bridge=WebPlanner(Path(tmp)/'profile',{'reply_timeout_seconds':8},lambda s:None)
        bridge.page=page;bridge.open=lambda:page
        self.page,self.bridge=page,bridge
        with patch('desktop_agent.web_planner.time.monotonic',clock.monotonic):
            return bridge.ask('prompt',{'session_id':'s','request_id':'r'},Path(tmp),Stop())
    def test_visible_json_is_saved_and_read_as_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=self.run_bridge(tmp,self.response())
            self.assertEqual(json.loads(path.read_text())['request_id'],'r')
            self.assertEqual(self.page.editor.clicks,1);self.assertEqual(self.page.editor.presses,1)
            self.assertIn('visible_json_saved_locally',(Path(tmp)/'web_status.json').read_text())
    def test_attachment_download_preferred(self):
        with tempfile.TemporaryDirectory() as tmp:
            link=Link();path=self.run_bridge(tmp,'JSON 파일을 받으세요.',link,self.response())
            self.assertTrue(path.exists());self.assertEqual(link.clicks,1)
            self.assertTrue((Path(tmp)/'downloaded_response.json').exists())
    def test_external_link_not_clicked(self):
        with tempfile.TemporaryDirectory() as tmp:
            link=Link(external=True);self.run_bridge(tmp,self.response(),link)
            self.assertEqual(link.clicks,0)
    def test_stale_reply_not_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError,'검증하지'):self.run_bridge(tmp,self.response('old'))
            self.assertFalse((Path(tmp)/'response.json').exists())
    def test_same_request_never_submitted_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_bridge(tmp,self.response())
            self.page.editor.text=''
            with self.assertRaisesRegex(RuntimeError,'다시 전송하지'):
                self.bridge.ask('prompt',{'session_id':'s','request_id':'r'},Path(tmp),Stop())
            self.assertEqual(self.page.editor.presses,1)

if __name__=='__main__':unittest.main()
