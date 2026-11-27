import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from desktop_agent.web_inputs import (ComposerSelectionError, EDITABLE_SELECTOR,
    choose_page, find_editor, focused_editor, location_kind)
from desktop_agent.web_planner import WebPlanner


class Editor:
    def __init__(self, *, visible=True, editable=True, **meta):
        self.visible=visible; self.editable=editable; self.disposed=False
        self.meta={'tag':'div','id':'','role':'textbox','label':'','placeholder':'',
                   'testid':'','connected':True,'editor_root':True,'restricted':False,**meta}
    def evaluate(self,expression):return dict(self.meta)
    def is_visible(self):return self.visible
    def is_editable(self,timeout=None):return self.editable
    def as_element(self):return self
    def dispose(self):self.disposed=True


class Group:
    def __init__(self,items):self.items=items
    def count(self):return len(self.items)
    def nth(self,index):return self.items[index]


class Page:
    def __init__(self, known=None, generic=None, *, visible=True, url='https://chatgpt.com/'):
        self.known=known or []; self.generic=generic or []; self.url=url
        self.visible=visible; self.closed=False; self.frames=[self]; self.focus=None
        self.ticks=0; self.on_tick=None
    def is_closed(self):return self.closed
    def evaluate(self,expression):return self.visible
    def locator(self,selector):return Group(self.generic if selector==EDITABLE_SELECTOR else self.known)
    def evaluate_handle(self,expression):
        return self.focus if self.focus is not None else SimpleNamespace(as_element=lambda:None,dispose=lambda:None)
    def wait_for_timeout(self,ms):
        self.ticks+=ms/1000
        if self.on_tick:self.on_tick()


class WebInputTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.bridge=WebPlanner(Path(self.temp.name)/'profile',{'composer_timeout_seconds':1},lambda s:None)
        self.stop=SimpleNamespace(is_set=lambda:False)

    def attach(self,page):
        self.bridge.page=page; self.bridge.context=SimpleNamespace(pages=[page])
        self.bridge.open=lambda:page

    def test_new_visible_chat_tab_selected_instead_of_old_tab(self):
        old=Page(visible=False); new=Page()
        self.assertIs(choose_page(SimpleNamespace(pages=[old,new]),old),new)

    def test_pinned_tab_is_preserved(self):
        old=Page(visible=False); new=Page()
        self.assertIs(choose_page(SimpleNamespace(pages=[old,new]),new,old),old)

    def test_multiple_windows_without_known_tab_require_selection(self):
        with self.assertRaises(ComposerSelectionError):
            choose_page(SimpleNamespace(pages=[Page(),Page()]),None)

    def test_unique_generic_editor_works_without_old_id(self):
        editor=Editor(placeholder='무엇이든 물어보세요')
        page=Page(generic=[editor])
        self.assertIs(find_editor(page,['#old-id']),editor)

    def test_hidden_and_search_editors_are_excluded(self):
        editor=Editor()
        page=Page(generic=[Editor(visible=False),Editor(label='검색'),Editor(restricted=True),editor])
        self.assertIs(find_editor(page,['#old-id']),editor)

    def test_multiple_usable_editors_are_not_arbitrarily_selected(self):
        with self.assertRaises(ComposerSelectionError):
            find_editor(Page(generic=[Editor(),Editor()]),['#old-id'])

    def test_contenteditable_child_is_not_a_second_editor(self):
        root=Editor()
        self.assertIs(find_editor(Page(generic=[root,Editor(editor_root=False)]),['#old-id']),root)

    def test_delayed_editor_is_waited_for(self):
        page=Page(); self.attach(page); editor=Editor()
        page.on_tick=lambda:page.generic.append(editor) if not page.generic else None
        with patch('desktop_agent.web_planner.time.monotonic',lambda:page.ticks):
            self.assertIs(self.bridge.composer(self.stop),editor)
        self.assertGreater(page.ticks,0)

    def test_stop_during_wait_does_not_continue(self):
        page=Page(); self.attach(page)
        stop=SimpleNamespace(is_set=lambda:page.ticks>0)
        with patch('desktop_agent.web_planner.time.monotonic',lambda:page.ticks):
            with self.assertRaises(InterruptedError):self.bridge.composer(stop)

    def test_diagnostics_on_failure_excludes_chat_text_and_url_parameters(self):
        page=Page(url='https://chatgpt.com/c/private-conversation?token=secret')
        self.attach(page)
        with patch('desktop_agent.web_planner.time.monotonic',lambda:page.ticks):
            with self.assertRaises(ComposerSelectionError):self.bridge.ready_composer(self.stop)
        data=(Path(self.temp.name)/'gpt_diagnostics.json').read_text(encoding='utf-8')
        self.assertNotIn('private-conversation',data); self.assertNotIn('secret',data)
        self.assertEqual(json.loads(data)['pages'][0]['generic'],[])

    def test_focus_registration_accepts_actual_editor_without_typing(self):
        page=Page(); editor=Editor(); page.focus=editor; self.attach(page)
        with patch('desktop_agent.web_planner.time.monotonic',lambda:page.ticks):
            self.bridge.bind_input(self.stop)
        self.assertIs(self.bridge.bound_editor,editor)
        self.assertIs(self.bridge.composer(self.stop),editor)

    def test_focus_registration_requires_click_not_hover(self):
        with self.assertRaises(ComposerSelectionError):focused_editor(Page())

    def test_stale_bound_editor_requires_rebinding(self):
        page=Page(generic=[Editor()]); self.attach(page)
        self.bridge.bound_page=page; self.bridge.bound_editor=Editor(connected=False)
        with self.assertRaisesRegex(ComposerSelectionError,'다시 지정'):
            self.bridge.composer(self.stop)

    def test_external_frames_and_sites_are_excluded(self):
        external=Page(generic=[Editor()],url='https://chatgpt.com.example.org/')
        page=Page(); page.frames.append(external)
        self.assertIsNone(find_editor(page,['#old-id']))
        self.assertEqual(location_kind(external.url),'other site')

    def test_check_input_does_not_submit_a_question(self):
        page=Page(generic=[Editor()]); self.attach(page)
        self.bridge.ask=Mock(side_effect=AssertionError('must not send'))
        self.bridge.check_input(self.stop)
        self.bridge.ask.assert_not_called()
        self.assertTrue((Path(self.temp.name)/'gpt_diagnostics.json').exists())

    def test_generation_guard_is_checked_after_waiting_for_composer(self):
        page=Page(); self.attach(page); editor=Mock(); generating=[False]
        def ready(stop):
            generating[0]=True
            return editor
        self.bridge.ready_composer=ready
        self.bridge.generating=lambda:generating[0]
        with self.assertRaisesRegex(RuntimeError,'응답 중'):
            self.bridge.ask('prompt',{'session_id':'s','request_id':'r'},Path(self.temp.name),self.stop)
        editor.fill.assert_not_called()
        editor.press.assert_not_called()
        self.assertFalse((Path(self.temp.name)/'web_status.json').exists())


if __name__=='__main__':unittest.main()
