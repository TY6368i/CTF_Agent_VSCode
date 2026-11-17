"""Visible ChatGPT web UI only: click/fill/submit, download/read DOM, persist JSON.
No model API or private ChatGPT endpoint requests are made by this module.
"""
import json
import time
from pathlib import Path
from urllib.parse import urlparse, urljoin
from .protocol import validate_reply, write_json
from .web_inputs import (ComposerSelectionError, choose_page, collect_editors,
                         find_editor, focused_editor, inspect_editor,
                         is_chat_url, location_kind)

DEFAULT_SELECTORS={
    'composer':['#prompt-textarea','textarea[data-id="root"]'],
    'assistant':'[data-message-author-role="assistant"]',
    'stop':['[data-testid="stop-button"]','button[aria-label="Stop generating"]','button[aria-label="생성 중지"]'],
}

class WebPlanner:
    def __init__(self,profile,config,log):
        self.profile=Path(profile); self.config=config; self.log=log
        self.playwright=None; self.context=None; self.page=None
        self.bound_page=None; self.bound_editor=None

    def open(self):
        from playwright.sync_api import sync_playwright
        try:
            # Sync Playwright keeps its event loop alive until stop(). Starting
            # another manager after a failed launch raises the asyncio error.
            if self.playwright is None:
                self.profile.mkdir(parents=True,exist_ok=True)
                self.playwright=sync_playwright().start()
            if self.context is None:
                channel=self.config.get('browser_channel','msedge')
                options={'headless':False,'accept_downloads':True,'no_viewport':True}
                if channel!='chromium': options['channel']=channel
                self.context=self.playwright.chromium.launch_persistent_context(str(self.profile),**options)
                self.context.on('close',self._context_closed)
                self.context.set_default_timeout(6000)
            self.page=choose_page(self.context,self.page,self.bound_page)
            if self.page is None or self.page.is_closed():
                self.page=self.context.new_page()
                self.page.goto('https://chatgpt.com/',wait_until='domcontentloaded',timeout=45000)
            self.page.bring_to_front()
            return self.page
        except ComposerSelectionError:
            # An ambiguous tab selection is not a driver failure. Leave the
            # browser and any existing user drafts open for correction.
            raise
        except Exception:
            # Roll back launch, page creation and navigation failures alike.
            # Keep the original error (including Edge's launch log) intact.
            try:
                self.close()
            except Exception as cleanup_error:
                self.log('GPT 브라우저 정리 중 추가 오류: '+str(cleanup_error))
            raise

    def _context_closed(self,context):
        # A user may close the dedicated Edge window. Keep the one driver;
        # restarting it from this event handler would nest the sync event loop.
        if context is self.context:
            self.context=None
            self.page=None
            self.bound_page=self.bound_editor=None

    def close(self):
        context,playwright=self.context,self.playwright
        # Clear state before close events fire, even if cleanup itself fails.
        self.context=self.page=self.playwright=None
        self.bound_page=self.bound_editor=None
        try:
            if context is not None: context.close()
        finally:
            # A disconnected/failed context must never skip driver cleanup.
            if playwright is not None: playwright.stop()

    def selectors(self,key):
        return self.config.get('selectors',{}).get(key,DEFAULT_SELECTORS[key])

    def composer(self,stop=None):
        deadline=time.monotonic()+self.config.get('composer_timeout_seconds',15)
        reason='GPT 입력창을 찾지 못했습니다.'
        while True:
            if stop is not None and stop.is_set(): raise InterruptedError('중지됨')
            if not is_chat_url(self.page.url):
                raise ComposerSelectionError('전용 브라우저에서 ChatGPT 로그인/인증을 완료하세요.')
            if self.bound_editor is not None:
                if self.page is self.bound_page and inspect_editor(self.bound_editor)['usable']:
                    return self.bound_editor
                raise ComposerSelectionError('지정한 GPT 입력창이 새로 렌더링되거나 닫혔습니다. GPT 입력창을 다시 지정하세요.')
            try:
                editor=find_editor(self.page,self.selectors('composer'))
                if editor is not None: return editor
            except ComposerSelectionError as exc:
                reason=str(exc)
            if time.monotonic()>=deadline:
                raise ComposerSelectionError(reason+' 로그인된 질문 화면에서 [GPT 입력창 지정 (4초)]을 누르고 입력창 안을 클릭하세요.')
            self.page.wait_for_timeout(250)

    def diagnostics(self,error=''):
        path=self.profile.parent/'gpt_diagnostics.json'
        report={'version':'4.2','error':error,'pages':[]}
        pages=self.context.pages if self.context is not None else []
        for index,page in enumerate(pages):
            if page.is_closed(): continue
            item={'index':index,'location':location_kind(page.url),'selected':page is self.page}
            if is_chat_url(page.url):
                _,configured=collect_editors(page,self.selectors('composer'))
                _,generic=collect_editors(page,self.selectors('composer'),generic=True)
                item.update(configured=configured,generic=generic)
            report['pages'].append(item)
        write_json(path,report)
        self.log('GPT 입력창 진단 파일: '+str(path))
        return path

    def ready_composer(self,stop=None):
        try:
            return self.composer(stop)
        except InterruptedError:
            raise
        except Exception as exc:
            try: self.diagnostics(str(exc))
            except Exception as diagnostic_error:
                self.log('GPT 진단 파일 저장 실패: '+type(diagnostic_error).__name__)
            raise

    def check_input(self,stop):
        self.open()
        self.ready_composer(stop)
        self.diagnostics()
        self.log('GPT 입력창 연결 확인 완료. 질문을 입력하거나 전송하지 않았습니다.')

    def bind_input(self,stop):
        # A DOM reference, not a desktop coordinate, ties this selection to
        # the program's dedicated browser and prevents cross-app clicks.
        if self.bound_editor is not None:
            try: self.bound_editor.dispose()
            except Exception: pass
        self.bound_editor=self.bound_page=None
        self.open()
        self.log('4초 안에 전용 Edge의 GPT 질문 입력창 안을 클릭하고 그대로 기다리세요.')
        deadline=time.monotonic()+4
        while time.monotonic()<deadline:
            if stop.is_set(): raise InterruptedError('중지됨')
            self.page.wait_for_timeout(100)
        if stop.is_set(): raise InterruptedError('중지됨')
        try:
            self.page=choose_page(self.context,self.page)
            if self.page is None or not is_chat_url(self.page.url):
                raise ComposerSelectionError('프로그램이 연 전용 Edge에서 GPT 입력창을 클릭하세요.')
            self.bound_editor=focused_editor(self.page)
            self.bound_page=self.page
            self.diagnostics()
            self.log('GPT 입력창 지정 완료. 이제 목표 실행을 누르세요. 질문은 아직 보내지 않았습니다.')
        except Exception as exc:
            self.diagnostics(str(exc))
            raise

    def generating(self):
        return any(self.page.locator(selector).count() and self.page.locator(selector).first.is_visible()
                   for selector in self.selectors('stop'))

    def ask(self,prompt,request,folder,stop):
        self.open()
        if urlparse(self.page.url).hostname!='chatgpt.com': raise RuntimeError('GPT 사이트의 로그인/인증을 직접 완료하세요.')
        if stop.is_set(): raise InterruptedError('중지됨')
        input_box=self.ready_composer(stop)
        if self.generating(): raise RuntimeError('GPT가 이미 응답 중입니다. 응답이 끝난 뒤 다시 시작하세요.')
        current=input_box.input_value() if input_box.evaluate('(e)=>e.tagName.toLowerCase()')=='textarea' else input_box.inner_text()
        if current.strip(): raise RuntimeError('GPT 입력창에 기존 초안이 있습니다. 직접 비운 뒤 다시 시작하세요.')
        assistant=self.page.locator(self.selectors('assistant'))
        before_count=assistant.count()
        state_path=Path(folder)/'web_status.json'
        if state_path.exists(): raise RuntimeError('같은 GPT 요청을 다시 전송하지 않습니다.')
        write_json(state_path,{'request_id':request['request_id'],'status':'submitting'})
        input_box.click(); input_box.fill(prompt)
        if stop.is_set(): raise InterruptedError('중지됨')
        input_box.press('Enter')
        write_json(state_path,{'request_id':request['request_id'],'status':'submitted'})
        self.log('GPT 웹에 질문을 입력했습니다. 답변 파일을 기다립니다…')
        deadline=time.monotonic()+self.config.get('reply_timeout_seconds',180)
        previous=''; stable_since=time.monotonic(); download_tried=False; last_error=''
        while time.monotonic()<deadline:
            if stop.is_set(): raise InterruptedError('중지됨')
            # Pump Playwright events; never a long blocking sleep.
            self.page.wait_for_timeout(700)
            if assistant.count()<=before_count: continue
            message=assistant.last
            content=message.inner_text()
            if content!=previous: previous=content; stable_since=time.monotonic(); continue
            if self.generating() or time.monotonic()-stable_since<3: continue
            # Prefer a user-visible JSON attachment. Never use a server-side filename as a local path.
            if not download_tried:
                links=message.locator('a')
                for index in range(links.count()):
                    link=links.nth(index); label=link.inner_text(); href=link.get_attribute('href') or ''
                    if '.json' not in label.lower() and '.json' not in href.lower(): continue
                    full=urljoin(self.page.url,href); parsed=urlparse(full)
                    if not (parsed.hostname=='chatgpt.com' or full.startswith('blob:https://chatgpt.com/')): continue
                    download_tried=True
                    try:
                        with self.page.expect_download(timeout=10000) as event: link.click()
                        download=event.value
                        dest=Path(folder)/'downloaded_response.json'; download.save_as(str(dest))
                        if dest.stat().st_size>100000: raise ValueError('응답 파일 크기 초과')
                        reply=validate_reply(dest.read_text(encoding='utf-8-sig'),request)
                        path=Path(folder)/'response.json'; write_json(path,reply)
                        write_json(state_path,{'status':'received','source':'download','request_id':request['request_id']})
                        return path
                    except Exception as exc: last_error=str(exc)
                    break
            # GPT accounts without file generation can still provide one visible JSON code block.
            snippets=message.locator('pre code').all_inner_texts()
            if not snippets: snippets=[content]
            for snippet in snippets:
                try: reply=validate_reply(snippet,request)
                except (ValueError,KeyError,TypeError) as exc: last_error=str(exc); continue
                path=Path(folder)/'response.json'; write_json(path,reply)
                write_json(state_path,{'status':'received','source':'visible_json_saved_locally','request_id':request['request_id']})
                self.log('GPT의 JSON 본문을 응답 파일로 저장했습니다.')
                return path
        # Keep only this response, not the complete chat history, for local debugging.
        (Path(folder)/'unparsed_response.txt').write_text(previous,encoding='utf-8')
        raise RuntimeError('GPT 응답 파일을 검증하지 못했습니다. 로그인/사용 한도/선택자/응답 형식을 확인하세요. '+last_error[:180])
