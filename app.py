"""Click-friendly Windows shell around one command and one COM worker."""
import sys
if sys.platform != 'win32':
    raise SystemExit('Windows에서 START.bat으로 실행하세요. tests/의 모의 검증은 Linux에서도 가능합니다.')
from kakao_uia_demo import tk, ttk, comtypes, ctypes
from tkinter.scrolledtext import ScrolledText
from tkinter import filedialog
import os
import queue
import threading
from pathlib import Path
from desktop_agent.protocol import new_id, write_json
from desktop_agent.engine import Agent, Jev
from desktop_agent.windows import WindowsDesktop, process_windows
from desktop_agent.codex_planner import CodexPlanner, CyberAccessRestricted
from desktop_agent.catalog import discover_apps, prepare_app, with_guest_catalog, ensure_kali_running
from desktop_agent.settings import (data_dir, load_settings, load_key, save_key,
                                    save_ssh_target, save_dashboard_settings)
from desktop_agent.ssh_transport import SSHTransport
from desktop_agent.guest_agent import GuestAgent
from desktop_agent.folder_agent import FolderAgent
from desktop_agent.ignite_agent import IgniteAgent, target_ip
from desktop_agent.ctf_agent import CtfAgent, parse_command as parse_ctf_command, load_previous_session
from desktop_agent.web_audit import WebAudit, target_url
from desktop_agent.web_integrity import WebIntegrity, ORIGIN as INTEGRITY_ORIGIN
from desktop_agent.budget import RunBudget, BudgetExpired

ROOT = Path(__file__).resolve().parent
DATA = data_dir()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('CTF Agent · Workspace')
        self.selected_folder = None
        self.last_ctf_folder = None
        self.geometry('1220x760')
        self.minsize(950, 610)
        self.configure(bg='#eaf0f4')
        self.events, self.jobs = queue.Queue(), queue.Queue()
        self.stop_event = threading.Event()
        self.busy, self.closing, self.secret_mode = False, False, False
        self.status = tk.StringVar(value='준비됨')
        self.folder_label = tk.StringVar(value='선택된 자료 폴더 없음')
        self.ssh_target_var = tk.StringVar()
        self.port_var = tk.StringVar(value='22')
        self.web_target_var = tk.StringVar()
        self.minutes_var = tk.StringVar(value='20')
        self._build_layout()
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.append('명령을 입력하거나 왼쪽 작업을 선택하세요. 최초 Codex 로그인은 LOGIN_CODEX.bat에서 진행합니다.')
        self.append('TryHackMe: 머신 시작·Kali VPN 연결 후 /ctf <실습 IP> <문제 한 문항>을 입력하세요.')
        self.append('직전 문항은 /계속 <추가 질문>으로 이어갈 수 있습니다. 답 후보는 플랫폼에서 직접 확인하세요.')
        try:
            self.settings = load_settings(DATA)
            self.key = load_key(DATA)
            self._sync_settings_controls()
        except Exception as exc:
            self.settings, self.key = None, ''
            self.append('설정 오류: ' + str(exc))
        threading.Thread(target=self.worker, daemon=True).start()
        self.entry.focus_set()
        self.after(100, self.poll)

    def _build_layout(self):
        font = '맑은 고딕'
        header = tk.Frame(self, bg='#103b55', height=68)
        header.pack(fill='x')
        header.pack_propagate(False)
        tk.Label(header, text='CTF  AGENT', fg='white', bg='#103b55',
                 font=(font, 17, 'bold')).pack(side='left', padx=(24, 10))
        tk.Label(header, text='실습 작업 공간', fg='#b8d8e8', bg='#103b55',
                 font=(font, 10)).pack(side='left')
        tk.Label(header, textvariable=self.status, fg='white', bg='#147da0',
                 font=(font, 10, 'bold'), padx=16, pady=8).pack(side='right', padx=20)

        body = tk.Frame(self, bg='#eaf0f4')
        body.pack(fill='both', expand=True)
        sidebar = tk.Frame(body, bg='#e3ebf0', width=188)
        sidebar.pack(side='left', fill='y')
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text='WORKSPACE', fg='#647c89', bg='#e3ebf0',
                 font=(font, 9, 'bold')).pack(anchor='w', padx=21, pady=(28, 13))
        for label, command in (
            ('CTF 문제', lambda: self._set_entry('/ctf ')),
            ('이전 문제 이어가기', lambda: self._set_entry('/계속 ')),
            ('웹 점검', self._prefill_web_check),
            ('자료 폴더', lambda: self._run_command('/폴더')),
            ('환경 점검', lambda: self._run_command('/점검')),
            ('Kali 연결 점검', lambda: self._run_command('/칼리점검')),
            ('실행 기록 열기', lambda: self._run_command('/로그')),
        ):
            tk.Button(sidebar, text=label, command=command, anchor='w',
                      relief='flat', bd=0, bg='#e3ebf0', fg='#173e55',
                      activebackground='#b8dce9', activeforeground='#073b56',
                      font=(font, 10), padx=20, pady=10, cursor='hand2').pack(fill='x', pady=2)
        tk.Label(sidebar, text='F8  ·  작업 중지', fg='#758d99', bg='#e3ebf0',
                 font=(font, 9)).pack(side='bottom', anchor='w', padx=21, pady=20)

        inspector = tk.Frame(body, bg='#f8fbfc', width=300,
                             highlightbackground='#d6e3ea', highlightthickness=1)
        inspector.pack(side='right', fill='y')
        inspector.pack_propagate(False)
        tk.Label(inspector, text='설정', fg='#153c53', bg='#f8fbfc',
                 font=(font, 15, 'bold')).pack(anchor='w', padx=22, pady=(26, 3))
        tk.Label(inspector, text='연결과 점검 대상을 조정합니다', fg='#6d8390', bg='#f8fbfc',
                 font=(font, 9)).pack(anchor='w', padx=22, pady=(0, 20))
        self._inspector_field(inspector, 'Kali SSH  ·  사용자명@IP', self.ssh_target_var)
        self._inspector_field(inspector, 'SSH 포트', self.port_var)
        self._inspector_field(inspector, '웹 점검 주소  ·  HTTPS', self.web_target_var)
        self._inspector_field(inspector, '작업 시간 제한  ·  분', self.minutes_var)
        tk.Button(inspector, text='변경 저장', command=self._save_panel_settings,
                  bg='#087ea3', fg='white', activebackground='#056887',
                  activeforeground='white', relief='flat', bd=0,
                  font=(font, 10, 'bold'), pady=10, cursor='hand2').pack(fill='x', padx=22, pady=(20, 8))
        tk.Button(inspector, text='이 주소 웹 점검', command=self._run_web_check,
                  bg='#dcecf2', fg='#12435b', activebackground='#c4e1eb',
                  relief='flat', bd=0, font=(font, 10), pady=10,
                  cursor='hand2').pack(fill='x', padx=22)
        tk.Label(inspector, text='실행 중 변경은 다음 작업부터 적용됩니다.\n웹 점검은 허가받은 주소만 입력하세요.',
                 fg='#6d8390', bg='#f8fbfc', justify='left', wraplength=255,
                 font=(font, 9)).pack(anchor='w', padx=22, pady=18)

        center = tk.Frame(body, bg='#eaf0f4')
        center.pack(side='left', fill='both', expand=True, padx=25, pady=24)
        tk.Label(center, text='작업 캔버스', fg='#103b55', bg='#eaf0f4',
                 font=(font, 20, 'bold')).pack(anchor='w')
        tk.Label(center, text='명령 한 줄로 시작하고, 진행 상황과 결과를 여기서 확인하세요.',
                 fg='#617a89', bg='#eaf0f4', font=(font, 10)).pack(anchor='w', pady=(3, 18))
        command_card = tk.Frame(center, bg='white', highlightbackground='#d6e3ea',
                                highlightthickness=1)
        command_card.pack(fill='x')
        tk.Label(command_card, text='무엇을 할까요?', bg='white', fg='#123e56',
                 font=(font, 13, 'bold')).pack(anchor='w', padx=19, pady=(18, 4))
        tk.Label(command_card, text='예: /ctf 10.10.12.34 user flag를 찾아줘',
                 bg='white', fg='#8095a1', font=(font, 9)).pack(anchor='w', padx=19)
        self.entry = ttk.Entry(command_card, font=(font, 11))
        self.entry.pack(fill='x', padx=19, pady=(13, 11), ipady=6)
        self.entry.bind('<Return>', self.submit)
        actions = tk.Frame(command_card, bg='white')
        actions.pack(fill='x', padx=19, pady=(0, 17))
        tk.Button(actions, text='실행  →', command=self.submit, bg='#087ea3', fg='white',
                  activebackground='#056887', activeforeground='white', relief='flat', bd=0,
                  font=(font, 10, 'bold'), padx=22, pady=9, cursor='hand2').pack(side='left')
        tk.Button(actions, text='중지  F8', command=self._stop_now, bg='#f1f5f7',
                  fg='#325267', activebackground='#dce8ed', relief='flat', bd=0,
                  font=(font, 10), padx=17, pady=9, cursor='hand2').pack(side='left', padx=9)
        tk.Button(actions, text='폴더 선택', command=lambda: self._run_command('/폴더'),
                  bg='white', fg='#087ea3', activebackground='#ecf7fb',
                  relief='flat', bd=0, font=(font, 10), padx=10, pady=9,
                  cursor='hand2').pack(side='right')
        tk.Label(center, textvariable=self.folder_label, fg='#6c8490', bg='#eaf0f4',
                 font=(font, 9), anchor='w').pack(fill='x', pady=(9, 18))
        tk.Label(center, text='실행 기록', fg='#153d53', bg='#eaf0f4',
                 font=(font, 12, 'bold')).pack(anchor='w', pady=(0, 8))
        self.output = ScrolledText(center, wrap='word', state='disabled',
                                   font=(font, 10), bg='white', fg='#24475a',
                                   insertbackground='#24475a', relief='flat', bd=0,
                                   padx=15, pady=13)
        self.output.pack(fill='both', expand=True)

    def _inspector_field(self, parent, title, variable):
        tk.Label(parent, text=title, fg='#4d6979', bg='#f8fbfc',
                 font=('맑은 고딕', 9, 'bold')).pack(anchor='w', padx=22, pady=(10, 6))
        field = ttk.Entry(parent, textvariable=variable, font=('맑은 고딕', 10))
        field.pack(fill='x', padx=22, ipady=5)
        return field

    def append(self, text):
        self.output.configure(state='normal')
        self.output.insert('end', text + '\n')
        self.output.see('end')
        self.output.configure(state='disabled')

    def _sync_settings_controls(self):
        if not self.settings:
            return
        host = self.settings['kali_ssh_host']
        self.ssh_target_var.set(self.settings['kali_ssh_user'] + '@' + host if host else '')
        self.port_var.set(str(self.settings['kali_ssh_port']))
        self.web_target_var.set(self.settings['web_target_url'])
        self.minutes_var.set(f"{self.settings['max_seconds'] / 60:g}")

    def _set_entry(self, value):
        if self.secret_mode:
            self.append('키 입력을 완료하거나 /취소로 나간 뒤 작업을 선택하세요.')
            return
        if self.busy:
            self.append('실행 중입니다. 중지 또는 완료 후 새 작업을 선택하세요.')
            return
        self.entry.delete(0, 'end')
        self.entry.insert(0, value)
        self.entry.focus_set()
        self.entry.icursor('end')

    def _run_command(self, value):
        if self.secret_mode:
            self.append('키 입력을 완료하거나 /취소로 나가세요.')
            return
        self._set_entry(value)
        if not self.busy:
            self.submit()

    def _prefill_web_check(self):
        url = self.web_target_var.get().strip()
        self._set_entry('/웹점검 ' + url if url else '/웹점검 ')

    def _run_web_check(self):
        try:
            url = target_url(self.web_target_var.get())
        except ValueError as exc:
            self.append('웹 대상 오류: ' + str(exc))
            return
        self._run_command('/웹점검 ' + url)

    def _save_panel_settings(self):
        try:
            self.settings = save_dashboard_settings(
                DATA, self.ssh_target_var.get(), self.port_var.get().strip(),
                self.web_target_var.get(), self.minutes_var.get().strip())
            self._sync_settings_controls()
            self.append('설정을 저장했습니다. 실행 중이면 다음 작업부터 적용됩니다.')
        except ValueError as exc:
            self.append('설정 오류: ' + str(exc))
        except OSError as exc:
            self.append('설정 저장 실패: ' + str(exc))

    def _stop_now(self):
        if self.busy:
            self.stop_event.set()
            self.status.set('중지 요청됨')
            self.append('새 실행을 중지하도록 요청했습니다. 진행 중인 원격 작업은 자체 제한 시간까지 남을 수 있습니다.')

    def begin_secret(self):
        self.secret_mode = True
        self.entry.delete(0, 'end')
        self.entry.configure(show='*')
        self.status.set('최초 설정: TypeSafe API 키 입력')
        self.append('TypeSafe API 키를 같은 입력칸에 넣고 Enter를 누르세요. Windows 사용자 계정으로 암호화해 저장합니다. /취소로 나갈 수 있습니다.')

    def submit(self, event=None):
        value = self.entry.get().strip()
        if not value:
            return
        if self.secret_mode:
            if value != '/취소':
                try:
                    save_key(DATA, value)
                    self.key = value
                except Exception as exc:
                    self.append('키 저장 실패: ' + str(exc))
                    return
            self.secret_mode = False
            self.entry.configure(show='')
            self.entry.delete(0, 'end')
            self.status.set('준비됨')
            return
        if value in ('/중지', '/stop', '중지'):
            self.stop_event.set()
            self.entry.delete(0, 'end')
            self.status.set('중지 요청됨')
            return
        if self.busy:
            self.append('이미 실행 중입니다. F8로 중지한 뒤 새 목표를 입력하세요.')
            return
        self.entry.delete(0, 'end')
        if value == '/폴더해제':
            self.selected_folder = None
            self.folder_label.set('선택된 자료 폴더 없음')
            self.append('첨부 폴더를 해제했습니다.')
            return
        if value == '/폴더' or value.startswith('/폴더 '):
            selected = value[4:].strip().strip('"') if value.startswith('/폴더 ') else filedialog.askdirectory(title='CTF 자료 폴더 선택')
            if selected:
                path = Path(selected).expanduser()
                if path.is_dir():
                    self.selected_folder = str(path.resolve())
                    self.folder_label.set('자료 폴더  ·  ' + self.selected_folder)
                    self.append('선택한 자료 폴더: ' + self.selected_folder)
                else:
                    self.append('폴더를 찾을 수 없습니다.')
            return
        if value == '/키설정':
            self.begin_secret()
            return
        if value == '/로그':
            DATA.mkdir(parents=True, exist_ok=True)
            os.startfile(str(DATA))
            return
        if value.startswith('/칼리설정'):
            try:
                parts = value.split()
                if len(parts) not in (2, 3) or parts[0] != '/칼리설정':
                    raise ValueError('예: /칼리설정 kali@172.30.1.33 (선택: 끝에 포트 번호)')
                self.settings = save_ssh_target(DATA, parts[1], int(parts[2]) if len(parts) == 3 else 22)
                self._sync_settings_controls()
                self.append('Kali 접속 정보를 저장했습니다. /칼리점검으로 확인하세요.')
            except Exception as exc:
                self.append('Kali 설정 오류: ' + str(exc))
            return
        try:
            self.settings = load_settings(DATA)
        except Exception as exc:
            self.append(str(exc))
            return
        if value == '/계속' or value.startswith('/계속 '):
            if self.last_ctf_folder is None:
                self.append('이어갈 CTF 작업이 없습니다. 먼저 /ctf로 시작하세요.')
                return
            if len(value) <= len('/계속 ') or len(value) > 4004:
                self.append('사용법: /계속 <추가 질문 한 문항>')
                return
        elif value == '/ctf' or value.startswith('/ctf '):
            try:
                parse_ctf_command(value)
            except ValueError as exc:
                self.append(str(exc))
                return
        elif value.startswith('/ignite'):
            try:
                pieces = value.split()
                if len(pieces) != 2 or pieces[0] != '/ignite':
                    raise ValueError('사용법: /ignite <TryHackMe 실습 머신 IP>')
                target_ip(pieces[1])
            except ValueError as exc:
                self.append(str(exc))
                return
        elif value.startswith('/웹점검'):
            try:
                pieces = value.split()
                if len(pieces) != 2 or pieces[0] != '/웹점검':
                    raise ValueError('사용법: /웹점검 https://소유한-도메인')
                target_url(pieces[1])
            except ValueError as exc:
                self.append(str(exc))
                return
        elif value.startswith('/무결성점검'):
            try:
                pieces = value.split()
                if len(pieces) != 2 or pieces[0] != '/무결성점검':
                    raise ValueError('사용법: /무결성점검 https://capstone12.duckdns.org')
                if target_url(pieces[1]) != INTEGRITY_ORIGIN:
                    raise ValueError('무결성 점검은 현재 소유 사이트 capstone12.duckdns.org만 지원합니다.')
            except ValueError as exc:
                self.append(str(exc))
                return
        elif value.startswith('/') and value not in ('/점검', '/칼리점검'):
            self.append('지원 명령: /ctf <IP> <문제내용> /계속 <추가 질문> /ignite <IP> /웹점검 <HTTPS URL> /무결성점검 <HTTPS URL> /폴더 [경로] /점검 /칼리점검 /로그 /중지')
            return
        self.busy = True
        self.stop_event.clear()
        self.status.set('연결 점검 중' if value in ('/점검', '/칼리점검') else '실행 중')
        if value not in ('/점검', '/칼리점검'):
            self.append('명령: ' + value)
        self.jobs.put((value, dict(self.settings), self.key, self.selected_folder))

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.stop_event.set()
        self.jobs.put(None)
        self.status.set('실행 프로세스를 정리하고 닫습니다…')
        # Keep the UI alive until child-process cleanup has completed.

    def worker(self):
        comtypes.CoInitialize()
        try:
            while True:
                job = self.jobs.get()
                if job is None:
                    break
                goal, settings, key, selected_folder = job
                budget = RunBudget(self.stop_event, settings['max_seconds'])
                folder = DATA / 'runs' / new_id()
                folder.mkdir(parents=True)
                log = lambda text: self.events.put(('log', text))
                planner = CodexPlanner(settings, log)
                result = None
                try:
                    if goal == '/칼리점검':
                        probe = SSHTransport(settings).probe(folder / 'ssh-probe', budget)
                        log('Kali: ' + probe['user'] + ' · ' + probe['home'] + ' · ' + probe['system'])
                        result = {'status': 'checked', 'reason': 'Kali SSH 키 인증과 Python 3 실행 확인 완료. 모델은 호출하지 않았습니다.'}
                        continue
                    if goal.startswith('/웹점검 '):
                        url = target_url(goal.split()[1])
                        transport = SSHTransport(settings)
                        vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                        if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                            transport.wait_ready(budget)
                        transport.probe(folder / 'ssh-probe', budget)
                        result = WebAudit(url, settings, budget, folder, log, transport).run()
                        continue
                    if goal.startswith('/무결성점검 '):
                        url = target_url(goal.split()[1])
                        transport = SSHTransport(settings)
                        vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                        if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                            transport.wait_ready(budget)
                        transport.probe(folder / 'ssh-probe', budget)
                        result = WebIntegrity(url, settings, budget, folder, log, transport).run()
                        continue
                    log('Codex CLI 연결을 확인합니다.')
                    health = planner.diagnose(folder / 'diagnostics', budget)
                    if goal.startswith('/ctf ') or goal.startswith('/계속 '):
                        previous = load_previous_session(self.last_ctf_folder) if goal.startswith('/계속 ') else None
                        ip, problem = (previous['target_ip'], goal[len('/계속 '):]) if previous else parse_ctf_command(goal)
                        transport = SSHTransport(settings)
                        vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                        if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                            transport.wait_ready(budget)
                        transport.probe(folder / 'ssh-probe', budget)
                        result = CtfAgent(ip, problem, planner, settings, budget, folder, log,
                                          previous=previous).run()
                        continue
                    if goal.startswith('/ignite '):
                        ip = target_ip(goal.split()[1])
                        transport = SSHTransport(settings)
                        vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                        if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                            transport.wait_ready(budget)
                        transport.probe(folder / 'ssh-probe', budget)
                        result = IgniteAgent(ip, planner, settings, budget, folder, log).run()
                        continue
                    if selected_folder and goal not in ('/점검', '/칼리점검'):
                        def connect_kali():
                            transport = SSHTransport(settings)
                            vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                            if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                                transport.wait_ready(budget)
                            return transport
                        result = FolderAgent(selected_folder, planner, connect_kali, budget,
                                             folder, settings, log).run(goal)
                        continue
                    if goal == '/점검':
                        apps = discover_apps()
                        log('Codex: ' + health['version'])
                        log('찾은 앱: ' + ', '.join(app['app_id'] for app in apps))
                        log('Jev 키: ' + ('등록됨' if key else '미등록'))
                        result = {'status': 'checked', 'reason': '로컬 설치·로그인 상태 점검 완료. 모델을 호출하거나 화면을 클릭하지 않았습니다.'}
                    else:
                        catalog = with_guest_catalog(discover_apps(), settings)
                        if not catalog:
                            raise RuntimeError('설치된 지원 앱을 찾지 못했습니다. 카카오톡·메모장·VirtualBox를 확인하세요.')
                        log('Codex가 작업 대상 앱을 해석합니다.')
                        resolved = planner.resolve_app(goal, catalog, folder / 'route', budget)
                        write_json(folder / 'route.accepted.json', resolved)
                        if resolved['app_id'] == 'unsupported':
                            raise RuntimeError(resolved['reason'] or '현재 지원 앱과 행동으로 수행할 수 없는 목표입니다.')
                        app = next(row for row in catalog if row['app_id'] == resolved['app_id'])
                        if app['app_id'] == 'kali_ssh':
                            vm = next((row for row in catalog if row['app_id'] == 'kali_vm'), None)
                            transport = SSHTransport(settings)
                            if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                                log('Kali가 부팅되어 SSH 포트를 열 때까지 기다립니다.')
                                transport.wait_ready(budget)
                            result = GuestAgent(transport, planner, budget, folder, settings, log).run(goal)
                            continue
                        if not key:
                            result = {'status': 'needs_user', 'reason': '화면 조작에는 Jev 키가 필요합니다. /키설정 후 목표를 다시 입력하세요.'}
                            continue
                        app = prepare_app(app, settings, folder / 'launch', budget, process_windows, log)
                        desktop = WindowsDesktop(app['processes'], window_title_scope=app.get('vm_name', ''))
                        agent = Agent(desktop, Jev(key, settings['jev_model'], budget), planner,
                                      budget, folder, log, app['processes'], settings)
                        result = agent.run(goal)
                except BudgetExpired as exc:
                    result = {'status': 'timeout', 'reason': str(exc)}
                except InterruptedError as exc:
                    result = {'status': 'stopped', 'reason': str(exc)}
                except CyberAccessRestricted as exc:
                    result = {'status': 'access_restricted', 'reason': str(exc)}
                except Exception as exc:
                    result = {'status': 'error', 'reason': str(exc)}
                finally:
                    if (goal.startswith('/ctf ') or goal.startswith('/계속 ')) and (folder / 'ctf-session.json').is_file():
                        self.last_ctf_folder = folder
                    if result is None:
                        result = {'status': 'error', 'reason': '결과를 얻지 못했습니다.'}
                    result['folder'] = str(folder)
                    write_json(folder / 'result.json', result)
                    self.events.put(('result', result))
        except Exception as exc:
            self.events.put(('log', '작업 스레드 오류: ' + str(exc)))
        finally:
            comtypes.CoUninitialize()
            self.events.put(('worker_closed', None))

    def poll(self):
        if self.busy and ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000:
            self.stop_event.set()
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'log':
                    self.append(value)
                    self.status.set(value[:90])
                elif kind == 'result':
                    self.busy = False
                    self.append(value['reason'])
                    if value.get('marker'):
                        self.append('관리자 확인용 표식: ' + value['marker'] + ' · 행 ID: ' + value['record_id'])
                    if value.get('flags'):
                        self.append('user 후보: ' + value['flags']['user'])
                        self.append('root 후보: ' + value['flags']['root'])
                        self.append('TryHackMe 정답 제출은 직접 확인하세요.')
                    if value.get('answer_candidate'):
                        self.append('답 후보: ' + value['answer_candidate'])
                        self.append('TryHackMe 정답 제출은 직접 확인하세요.')
                    self.append('기록: ' + value['folder'])
                    self.status.set({'completed': '완료', 'checked': '점검 완료', 'stopped': '중지됨',
                                     'timeout': '시간 종료', 'error': '오류', 'needs_user': '추가 확인 필요',
                                     'paused': '실행 한도 도달', 'access_restricted': '접근 제한'}.get(value['status'], value['status']))
                elif kind == 'worker_closed':
                    if self.closing:
                        self.destroy()
                        return
                    self.busy = False
                    self.status.set('실행 스레드 종료됨 — 프로그램을 다시 시작하세요.')
        except queue.Empty:
            pass
        self.after(100, self.poll)


if __name__ == '__main__':
    App().mainloop()
