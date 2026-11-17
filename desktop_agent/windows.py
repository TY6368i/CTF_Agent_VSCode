"""UIA + Win32 + local OCR. Only user-selected process names are in scope."""
import os
import json
import time
import tempfile
import subprocess
from collections import deque
from pathlib import Path
import psutil
import win32api
import win32con
import win32gui
import win32process
from pywinauto import Desktop, mouse, keyboard
from PIL import ImageGrab, Image, ImageChops, ImageStat
from kakao_uia_demo import ocr_rows, safe
from .protocol import new_id
from .budget import check_stop
from .process_runner import run_process


def literal_keys(text):
    return ''.join('{'+c+'}' if c in '+^%~(){}' else c for c in text)

def root(hwnd): return win32gui.GetAncestor(hwnd,win32con.GA_ROOT)

def process_windows(names):
    rows=[]
    def collect(hwnd,_):
        if not win32gui.IsWindowVisible(hwnd): return
        try:
            pid=win32process.GetWindowThreadProcessId(hwnd)[1]; proc=psutil.Process(pid)
            if proc.name().lower() not in names or pid==os.getpid(): return
            title=win32gui.GetWindowText(hwnd)
            if 'ChatGPT' in title: return # dedicated planner surface is not a target
            rect=list(win32gui.GetWindowRect(hwnd))
            if rect[2]-rect[0]<100 or rect[3]-rect[1]<100: return
            rows.append({'hwnd':hwnd,'pid':pid,'created':proc.create_time(),'process':proc.name(),
                         'title':title,'rect':rect,'minimized':bool(win32gui.IsIconic(hwnd))})
        except (psutil.Error,OSError): pass
    win32gui.EnumWindows(collect,None)
    return sorted(rows,key=lambda w:(w['minimized'],-(w['rect'][2]-w['rect'][0])*(w['rect'][3]-w['rect'][1])))

class WindowsDesktop:
    def __init__(self,names,publish=None,anchor=None,window_title_scope=""):
        self.names={s.strip().lower() for s in names if s.strip()}
        self.window_title_scope=window_title_scope
        self.publish=publish or (lambda obs:None)
        self.anchor=anchor; self.last_hwnd=None; self.snapshot=None; self.refs={}; self.image=None

    def check_stop(self,stop):
        check_stop(stop)

    def identity(self,hwnd):
        if not win32gui.IsWindow(hwnd): raise RuntimeError('대상 창이 닫혔습니다.')
        pid=win32process.GetWindowThreadProcessId(hwnd)[1]; proc=psutil.Process(pid)
        if proc.name().lower() not in self.names: raise RuntimeError('대상 프로세스 범위가 아닙니다.')
        if self.window_title_scope and self.window_title_scope.casefold() not in win32gui.GetWindowText(hwnd).casefold():
            raise RuntimeError('선택한 Kali VM 창이 아닙니다.')
        return hwnd,pid,proc.create_time()

    def focus(self,window,stop):
        self.check_stop(stop)
        if self.identity(window['hwnd'])!=(window['hwnd'],window['pid'],window['created']): raise RuntimeError('창의 실행 상태가 바뀌었습니다.')
        wrapper=Desktop(backend='win32').window(handle=window['hwnd']).wrapper_object()
        if wrapper.is_minimized(): wrapper.restore()
        wrapper.set_focus(); time.sleep(.15)
        self.check_stop(stop)
        if root(win32gui.GetForegroundWindow())!=window['hwnd']: raise RuntimeError('창 활성화에 실패했습니다.')
        return wrapper

    def read_value(self,wrapper):
        for name in ('get_value','window_text'):
            try:
                value=getattr(wrapper,name)()
                if isinstance(value,str): return value.rstrip('\r\n')
            except Exception: pass
        return None

    def get_ocr(self,window,image,stop):
        scale=min(2.0,2000/max(image.size))
        resized=image.resize((max(1,round(image.width*scale)),max(1,round(image.height*scale))),Image.Resampling.LANCZOS)
        script=Path(__file__).resolve().parents[1]/'windows_ocr.ps1'
        powershell=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
        with tempfile.TemporaryDirectory(prefix='jev_ocr_') as tmp:
            src=Path(tmp)/'screen.png'; dst=Path(tmp)/'ocr.json'; resized.save(src)
            env=dict(os.environ,KAKAO_UI_OCR_IMAGE=str(src),KAKAO_UI_OCR_RESULT=str(dst))
            self.check_stop(stop)
            run_process([str(powershell),'-NoLogo','-NoProfile','-NonInteractive','-Command',script.read_text(encoding='utf-8-sig')],
                        env=env,folder=tmp,stop=stop,timeout=40,prefix='ocr')
            self.check_stop(stop)
            if not dst.exists(): raise RuntimeError('Windows OCR 응답 없음')
            data=json.loads(dst.read_text(encoding='utf-8-sig'))
            if not data.get('ok'): raise RuntimeError(data.get('error','OCR 실패'))
        return ocr_rows(data,window['rect'][:2],image.size,resized.size)

    def observe(self,step,stop):
        self.check_stop(stop)
        windows=process_windows(self.names)
        if self.window_title_scope:
            windows=[w for w in windows if self.window_title_scope.casefold() in w['title'].casefold()]
        if not windows: raise RuntimeError('작업 대상 앱의 창을 찾지 못했습니다. 앱 종료·권한·잠금 상태를 확인하세요.')
        foreground=root(win32gui.GetForegroundWindow())
        hint=step['target']['window_title'] if step else ''
        matches=[w for w in windows if hint and hint.casefold() in w['title'].casefold()]
        if matches: window=matches[0]; reason='계획의 창 제목 힌트'
        else:
            window=next((w for w in windows if w['hwnd']==foreground),None); reason='현재 활성 대상 창'
            if window is None:
                window=next((w for w in windows if w['hwnd']==self.last_hwnd),windows[0]); reason='직전 대상 또는 가장 큰 대상 창'
        self.focus(window,stop)
        window['rect']=list(win32gui.GetWindowRect(window['hwnd']))
        l,t,r,b=window['rect']
        vx,vy=win32api.GetSystemMetrics(76),win32api.GetSystemMetrics(77)
        if l<vx or t<vy or r>vx+win32api.GetSystemMetrics(78) or b>vy+win32api.GetSystemMetrics(79):
            raise RuntimeError('대상 창 전체가 모니터 안에 보이도록 옮겨 주세요.')
        self.last_hwnd=window['hwnd']; self.refs={}
        sid=new_id(); elements=[]; errors=[]; counts={}
        self.image=ImageGrab.grab(bbox=tuple(window['rect']),all_screens=True).convert('RGB')
        for backend in ('uia','win32'):
            start=len(elements); started=time.monotonic()
            try:
                wrapper=Desktop(backend=backend).window(handle=window['hwnd']).wrapper_object()
                todo=deque([(wrapper,0)])
                while todo and len(elements)-start<250 and time.monotonic()-started<10:
                    self.check_stop(stop)
                    wrapper,depth=todo.popleft()
                    try:
                        rect=wrapper.rectangle(); box=[rect.left,rect.top,rect.right,rect.bottom]
                        if not wrapper.is_visible() or rect.width()<=0 or rect.height()<=0: continue
                        role=str(safe(lambda:wrapper.element_info.control_type,''))
                        cls=str(safe(wrapper.class_name,'')); name=str(safe(wrapper.window_text,''))[:1000]
                        editable=role.lower()=='edit' or 'edit' in cls.lower()
                        key=f'{sid}:{backend}:{len(elements)}'
                        row={'id':key,'source':backend,'name':name,'role':role or cls,'class':cls,'rect':box,
                             'visible':True,'enabled':safe(wrapper.is_enabled,False),'editable':editable,
                             'value':self.read_value(wrapper) if editable else None}
                        elements.append(row); self.refs[key]=wrapper
                        if depth<7: todo.extend((child,depth+1) for child in wrapper.children())
                    except InterruptedError: raise
                    except Exception as exc: errors.append(backend+': '+str(exc)[:160])
                if todo: errors.append(backend+': 탐색 개수/시간 제한으로 일부 생략')
            except InterruptedError: raise
            except Exception as exc: errors.append(backend+': '+str(exc)[:200])
            counts[backend]=len(elements)-start
        self.check_stop(stop)
        ocr_ok=False
        try:
            for row in self.get_ocr(window,self.image,stop):
                key=f'{sid}:ocr:{len(elements)}'
                elements.append({'id':key,'source':'ocr','name':row['name'],'role':row['type'],
                    'rect':row['rect'],'visible':True,'enabled':True,'editable':False,'value':None})
            ocr_ok=True
        except InterruptedError: raise
        except Exception as exc: errors.append('ocr: '+str(exc)[:300])
        counts['ocr']=sum(e['source']=='ocr' for e in elements)
        if self.anchor and self.anchor['identity']==list(self.identity(window['hwnd'])):
            width,height=r-l,b-t
            if self.anchor['size']==[width,height]:
                ax,ay=self.anchor['point']; box=[l+ax-25,t+ay-12,l+ax+25,t+ay+12]
                # This is a user-supplied input point, not an automatically detected text box.
                text=' '.join(e['name'] for e in elements if e['source']=='ocr' and abs((e['rect'][1]+e['rect'][3])/2-(t+ay))<18)
                elements.append({'id':f'{sid}:anchor','source':'anchor','name':'사용자가 지정한 입력 위치','role':'Edit',
                                 'rect':box,'visible':True,'enabled':True,'editable':True,'value':text if ocr_ok else None})
        inputs=[e['rect'] for e in elements if e['editable']]
        for row in elements:
            box=row['rect']
            row['in_input']=any(box[0]>=x1 and box[1]>=y1 and box[2]<=x2 and box[3]<=y2 for x1,y1,x2,y2 in inputs)
        if list(win32gui.GetWindowRect(window['hwnd']))!=window['rect']: raise RuntimeError('관찰 중 창 위치가 바뀌었습니다.')
        self.snapshot={'snapshot_id':sid,'window':window,'windows':windows,'window_selection':reason,
                       'read_counts':counts,'read_errors':errors[:20],'ocr_ok':ocr_ok,'elements':elements}
        self.publish(self.snapshot)
        return self.snapshot

    def execute(self,candidate,step,stop):
        self.check_stop(stop)
        if not self.snapshot or candidate['snapshot_id']!=self.snapshot['snapshot_id']: raise RuntimeError('오래된 화면 후보')
        window=self.snapshot['window']; row=candidate['element']; action=candidate['action']
        if action!=step['action']: raise RuntimeError('계획과 실행 종류 불일치')
        self.focus(window,stop)
        if list(win32gui.GetWindowRect(window['hwnd']))!=window['rect']: raise RuntimeError('창 좌표가 바뀌었습니다.')
        l,t,r,b=row['rect']; point=((l+r)//2,(t+b)//2)
        if root(win32gui.WindowFromPoint(point))!=window['hwnd']: raise RuntimeError('대상이 다른 창에 가려졌습니다.')
        if row['source'] in ('ocr','anchor'):
            local=(l-window['rect'][0],t-window['rect'][1],r-window['rect'][0],b-window['rect'][1])
            previous=self.image.crop(local); current=ImageGrab.grab(bbox=(l,t,r,b),all_screens=True).convert('RGB')
            diff=ImageStat.Stat(ImageChops.difference(previous,current))
            if sum(diff.mean)/len(diff.mean)>10: raise RuntimeError('대상 주변 화면이 변했습니다. 재관찰 필요')
        else:
            wrapper=self.refs[row['id']]; wrapper.verify_actionable()
            rect=wrapper.rectangle()
            if [rect.left,rect.top,rect.right,rect.bottom]!=row['rect']: raise RuntimeError('요소 위치가 바뀌었습니다.')
            if str(safe(wrapper.window_text,''))[:1000]!=row['name']: raise RuntimeError('요소 내용이 바뀌었습니다.')
        self.check_stop(stop)
        if action in ('click','double_click'):
            (mouse.double_click if action=='double_click' else mouse.click)(coords=point)
            return
        if action=='scroll': mouse.scroll(coords=point,wheel_dist=3 if step['value']=='up' else -3); return
        if not row['editable']: raise RuntimeError('확인되지 않은 입력 대상')
        current_value=self.read_value(self.refs[row['id']]) if row['source'] in ('uia','win32') else row['value']
        if action=='type_text' and current_value!='': raise RuntimeError('빈 입력창이 아니므로 입력 중단')
        if action=='press_key' and step['value']=='ENTER':
            if window['process'].lower()=='kakaotalk.exe' and step['expected']['kind']!='message_sent':
                raise RuntimeError('카카오톡 Enter는 메시지 원문 검증이 있는 전송 계획에서만 지원합니다.')
            if step['expected']['kind']=='message_sent' and current_value!=step['expected']['value']:
                raise RuntimeError('전송할 원문과 현재 입력 내용이 다릅니다.')
        mouse.click(coords=point)
        self.check_stop(stop)
        if root(win32gui.GetForegroundWindow())!=window['hwnd']: raise RuntimeError('키보드 포커스 창 변경')
        if row['source'] in ('uia','win32') and self.read_value(self.refs[row['id']])!=current_value:
            raise RuntimeError('입력 직전 텍스트가 바뀌었습니다.')
        self.check_stop(stop)
        if action=='type_text': keyboard.send_keys(literal_keys(step['value']),with_spaces=True,vk_packet=True,pause=.02)
        else:
            keys={'ENTER':'{ENTER}','ESC':'{ESC}','TAB':'{TAB}','CTRL+F':'^f','CTRL+A':'^a','F5':'{F5}'}
            keyboard.send_keys(keys[step['value']],pause=.02)

    def capture_anchor(self):
        point=win32api.GetCursorPos(); hwnd=root(win32gui.WindowFromPoint(point)); ident=self.identity(hwnd)
        l,t,r,b=win32gui.GetWindowRect(hwnd)
        self.anchor={'identity':list(ident),'point':[point[0]-l,point[1]-t],'size':[r-l,b-t]}
        return self.anchor
