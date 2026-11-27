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
import socket
import time
import webbrowser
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
from desktop_agent.ctf_agent import (CtfAgent, parse_command as parse_ctf_command,
                                     parse_dreamhack_command, load_previous_session,
                                     latest_session_folder)
from desktop_agent.ctf_intent import natural_ctf_target
from desktop_agent.web_audit import WebAudit, target_url
from desktop_agent.web_integrity import WebIntegrity, ORIGIN as INTEGRITY_ORIGIN
from desktop_agent.budget import RunBudget, BudgetExpired
from desktop_agent.dashboard_bridge import DashboardRecorder, infer_category
from desktop_agent.step_observer import attempted, emit, observed_phase
from desktop_agent.chat_context import open_conversation, legacy_chat_turn
from desktop_agent.chat_history import ChatHistory, ChatConflictError
from desktop_agent.ctf_chat_context import CtfChatContext
from desktop_agent.chat_intent import classify_followup
from desktop_agent.chat_reply import answer_chat_turn
from desktop_agent.dialog_goal import DialogGoal
from desktop_agent.dialog_goal_runner import run_goal_dialog, remember_cancelled_chat
from desktop_agent.dialog_goal_ui import DialogGoalPanel

ROOT = Path(__file__).resolve().parent
DATA = data_dir()
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('CTF Agent · Workspace')
        self.selected_folder = None
        self.reference_paths = []
        self.image_paths = []
        self._image_previews = {}
        self._clipboard_image_paths = set()
        self.conversation = open_conversation(DATA)
        self.ctf_context = CtfChatContext(DATA)
        self.dialog_goal = DialogGoal(DATA)
        self.last_ctf_folder = self.ctf_context.folder
        self.geometry('1220x760')
        self.minsize(950, 610)
        self.configure(bg='#eaf0f4')
        self.events, self.jobs = queue.Queue(), queue.Queue()
        self.dashboard_controls = queue.Queue()
        self.dashboard_server = None
        self._last_goal_render = 0.0
        self.stop_event = threading.Event()
        self.busy, self.closing, self.secret_mode = False, False, False
        self.status = tk.StringVar(value='준비됨')
        self.folder_label = tk.StringVar(value='자료 폴더 없음')
        self.chat_ctf_target = ''
        self.chat_target_label = tk.StringVar(value='')
        self.ssh_target_var = tk.StringVar()
        self.port_var = tk.StringVar(value='22')
        self.web_target_var = tk.StringVar()
        self.minutes_var = tk.StringVar(value='20')
        self._build_layout()
        self._refresh_conversation()
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.append('에이전트: 현재 실습 주소와 목표를 적고 자료를 첨부하세요. 실행 결과를 보고 같은 대화에서 다음 질문을 이어갈 수 있습니다. 최초 Codex 로그인은 LOGIN_CODEX.bat에서 진행합니다.')
        try:
            self.settings = load_settings(DATA)
            self.key = load_key(DATA)
            self._sync_settings_controls()
        except Exception as exc:
            self.settings, self.key = None, ''
            self.append('설정 오류: ' + str(exc))
        threading.Thread(target=self.worker, daemon=True).start()
        self._start_dashboard()
        self.entry.focus_set()
        self.after(100, self.poll)

    def _start_dashboard(self):
        try:
            import uvicorn
            from dashboard import app as dashboard_api
            dashboard_api.control_handler = lambda action, goal: self.dashboard_controls.put((action, goal))
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(dashboard_api.app, host='127.0.0.1',
                                                  port=port, log_level='warning'))
            self.dashboard_server = server
            threading.Thread(target=server.run, daemon=True).start()
            def open_when_ready():
                for _ in range(100):
                    if server.started:
                        webbrowser.open(f'http://127.0.0.1:{port}/')
                        return
                    time.sleep(.1)
            threading.Thread(target=open_when_ready, daemon=True).start()
            self.append(f'대시보드: http://127.0.0.1:{port}/')
        except Exception as exc:
            self.append('대시보드 시작 오류: ' + str(exc))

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
            ('Dreamhack 문제', lambda: self._set_entry('/드림핵 ')),
            ('이전 문제 이어가기', lambda: self._set_entry('/계속 ')),
            ('웹 점검', self._prefill_web_check),
            ('자료 폴더', self._choose_folder),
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
        center.pack(side='left', fill='both', expand=True, padx=25, pady=16)
        tk.Label(center, text='CTF 대화', fg='#103b55', bg='#eaf0f4',
                 font=(font, 20, 'bold')).pack(anchor='w')
        tk.Label(center, text='목표와 자료를 보내면 실행 과정이 여기에 표시됩니다.',
                 fg='#617a89', bg='#eaf0f4', font=(font, 10)).pack(anchor='w', pady=(3, 10))
        command_card = tk.Frame(center, bg='white', highlightbackground='#d6e3ea',
                                highlightthickness=1)
        command_card.pack(fill='x')
        tk.Label(command_card, text='어떤 문제를 풀까요?', bg='white', fg='#123e56',
                 font=(font, 13, 'bold')).pack(anchor='w', padx=19, pady=(10, 3))
        composer = tk.Frame(command_card, bg='white')
        composer.pack(fill='x', padx=19, pady=(8, 4))
        self.entry = tk.Text(composer, height=2, wrap='word', font=(font, 11),
                             bg='#f8fbfd', fg='#183d51', relief='solid', bd=1,
                             highlightthickness=0, padx=10, pady=8, undo=True)
        self.entry.pack(fill='x')
        self.entry.bind('<Return>', self._on_composer_return)
        self.entry.bind('<Shift-Return>', self._insert_composer_newline)
        self.entry.bind('<Control-v>', self._on_composer_paste)
        self.secret_entry = ttk.Entry(composer, font=(font, 11), show='*')
        self.secret_entry.bind('<Return>', self.submit)
        context_row = tk.Frame(command_card, bg='white')
        context_row.pack(fill='x', padx=19, pady=(0, 4))
        self.target_chip = tk.Frame(context_row, bg='#e9ecff')
        tk.Label(self.target_chip, textvariable=self.chat_target_label,
                 bg='#e9ecff', fg='#3d4085', font=(font, 9),
                 padx=8, pady=4).pack(side='left')
        self.folder_chip = tk.Frame(context_row, bg='#e6f3f5')
        tk.Label(self.folder_chip, textvariable=self.folder_label,
                 bg='#e6f3f5', fg='#176073', font=(font, 9),
                 padx=8, pady=4).pack(side='left')
        tk.Button(self.folder_chip, text='×', command=self._detach_folder,
                  bg='#e6f3f5', fg='#176073', relief='flat', bd=0,
                  cursor='hand2').pack(side='left', padx=(0, 4))
        self.image_row = tk.Frame(context_row, bg='white')
        self.reference_row = tk.Frame(context_row, bg='white')
        actions = tk.Frame(command_card, bg='white')
        actions.pack(fill='x', padx=19, pady=(0, 0))
        tk.Button(actions, text='보내기  →', command=self.submit, bg='#087ea3', fg='white',
                  activebackground='#056887', activeforeground='white', relief='flat', bd=0,
                  font=(font, 10, 'bold'), padx=22, pady=6, cursor='hand2').pack(side='left')
        tk.Button(actions, text='중지  F8', command=self._stop_now, bg='#f1f5f7',
                  fg='#325267', activebackground='#dce8ed', relief='flat', bd=0,
                  font=(font, 10), padx=17, pady=6, cursor='hand2').pack(side='left', padx=9)
        tk.Button(actions, text='새 작업', command=self._clear_chat_context,
                  bg='white', fg='#597484', activebackground='#ecf7fb',
                  relief='flat', bd=0, font=(font, 10), padx=7, pady=6,
                  cursor='hand2').pack(side='right')
        attach_actions = tk.Frame(command_card, bg='white')
        attach_actions.pack(fill='x', padx=19, pady=(0, 8))
        tk.Button(attach_actions, text='자료 폴더 첨부', command=self._choose_folder,
                  bg='white', fg='#087ea3', activebackground='#ecf7fb',
                  relief='flat', bd=0, font=(font, 10), padx=10, pady=6,
                   cursor='hand2').pack(side='left')
        tk.Button(attach_actions, text='파일 첨부', command=self._choose_file,
                  bg='white', fg='#087ea3', activebackground='#ecf7fb',
                  relief='flat', bd=0, font=(font, 10), padx=10, pady=6,
                   cursor='hand2').pack(side='left', padx=4)
        tk.Button(attach_actions, text='사진 첨부', command=self._choose_image,
                  bg='white', fg='#087ea3', activebackground='#ecf7fb',
                  relief='flat', bd=0, font=(font, 10), padx=8, pady=6,
                  cursor='hand2').pack(side='left')
        tk.Button(attach_actions, text='참고 PDF·텍스트', command=self._choose_reference,
                  bg='white', fg='#087ea3', activebackground='#ecf7fb',
                  relief='flat', bd=0, font=(font, 10), padx=8, pady=6,
                  cursor='hand2').pack(side='left', padx=4)
        self.goal_panel = DialogGoalPanel(command_card,
            on_start=self._start_dialog_goal, on_pause=self._pause_dialog_goal,
            on_resume=self._resume_dialog_goal, on_end=self._end_dialog_goal)
        self.goal_panel.pack(fill='x', padx=19, pady=(0, 8))
        tk.Label(center, text='대화와 실행 과정', fg='#153d53', bg='#eaf0f4',
                 font=(font, 12, 'bold')).pack(anchor='w', pady=(0, 8))
        self.output = ScrolledText(center, wrap='word', state='disabled',
                                   font=(font, 10), bg='white', fg='#24475a',
                                   insertbackground='#24475a', relief='flat', bd=0,
                                   padx=15, pady=13)
        self.output.pack(fill='both', expand=True)
        self.output.tag_configure('user', background='#e2f2fa', foreground='#123e56',
                                  lmargin1=18, lmargin2=18, rmargin=16,
                                  spacing1=8, spacing3=9)
        self.output.tag_configure('assistant', background='#f1f6f8',
                                  foreground='#173e55', lmargin1=8, lmargin2=8,
                                  rmargin=20, spacing1=8, spacing3=9)
        self.output.tag_configure('event', foreground='#24475a',
                                  lmargin1=6, lmargin2=6, spacing3=4)

    def _inspector_field(self, parent, title, variable):
        tk.Label(parent, text=title, fg='#4d6979', bg='#f8fbfc',
                 font=('맑은 고딕', 9, 'bold')).pack(anchor='w', padx=22, pady=(10, 6))
        field = ttk.Entry(parent, textvariable=variable, font=('맑은 고딕', 10))
        field.pack(fill='x', padx=22, ipady=5)
        return field

    def append(self, text):
        self.output.configure(state='normal')
        if text.startswith('명령: '):
            message = text[len('명령: '):]
            if self.selected_folder:
                kind = '파일' if Path(self.selected_folder).is_file() else '폴더'
                message += '\n자료 ' + kind + ': ' + self.selected_folder
            if self.image_paths:
                message += '\n사진: ' + ', '.join(Path(path).name for path in self.image_paths)
            if self.reference_paths:
                message += '\n참고 문서: ' + ', '.join(Path(path).name for path in self.reference_paths)
            self.output.insert('end', '나  ·  ' + message + '\n\n', 'user')
        elif text.startswith('에이전트: '):
            self.output.insert('end', '에이전트  ·  ' + text[len('에이전트: '):] + '\n\n',
                               'assistant')
        else:
            self.output.insert('end', text + '\n', 'event')
        self.output.see('end')
        self.output.configure(state='disabled')

    def _refresh_conversation(self):
        """Reload turns written by this window or the terminal chat client."""
        self.conversation = open_conversation(DATA)
        self.last_ctf_folder = self.ctf_context.folder
        target = ''
        if self.last_ctf_folder is not None:
            try:
                target = load_previous_session(self.last_ctf_folder)['target_ip']
            except (OSError, ValueError, KeyError):
                pass
        self._set_chat_target(target)
        self.output.configure(state='normal')
        self.output.delete('1.0', 'end')
        for row in self.conversation.messages:
            label, tag = ('나  ·  ', 'user') if row['role'] == 'user' else ('에이전트  ·  ', 'assistant')
            self.output.insert('end', label + row['text'] + '\n\n', tag)
        self.output.configure(state='disabled')
        self.output.see('end')
        self._refresh_goal_panel()

    def _refresh_goal_panel(self):
        state = self.dialog_goal.snapshot()
        self.goal_panel.render(state['status'], state['goal'], state['remaining_seconds'],
                               self.busy, mode=state['mode'], seconds=state['seconds'])

    def _start_dialog_goal(self, mode, minutes):
        if self.busy:
            self.append('현재 작업을 중지하거나 완료한 뒤 대화 목표를 시작하세요.')
            return
        message = self._composer_text()
        try:
            self.dialog_goal.configure(message, mode=mode,
                                       seconds=minutes * 60 if mode == 'timed' else None)
        except (ValueError, OSError) as exc:
            self.append('대화 목표 오류: ' + str(exc))
            return
        self._refresh_goal_panel()
        self.submit()

    def _pause_dialog_goal(self):
        if self.busy:
            self.stop_event.set()
        try:
            self.dialog_goal.pause()
            self._refresh_goal_panel()
        except (ValueError, OSError) as exc:
            self.append('대화 일시정지 오류: ' + str(exc))

    def _resume_dialog_goal(self, message='', seconds=None):
        if self.busy:
            return
        try:
            state = self.dialog_goal.snapshot()
            if state['status'] == 'expired' and seconds is None:
                seconds = self.goal_panel.duration_seconds()
            state = self.dialog_goal.resume(seconds=seconds)
        except (ValueError, OSError) as exc:
            self.append('대화 재개 오류: ' + str(exc))
            return
        self._refresh_goal_panel()
        self._composer_set(message or state['pending_message'] or '앞선 문답을 참고해서 대화 목표를 이어가 줘.')
        self.submit()

    def _end_dialog_goal(self):
        if self.busy:
            self.append('진행 중인 답변을 먼저 중지하세요.')
            return
        try:
            self.dialog_goal.clear()
            self._refresh_goal_panel()
        except (ValueError, OSError) as exc:
            self.append('대화 목표 종료 오류: ' + str(exc))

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
        self._composer_set(value)

    def _composer_text(self):
        return self.entry.get('1.0', 'end-1c').strip()

    def _composer_set(self, value):
        self.entry.delete('1.0', 'end')
        self.entry.insert('1.0', value)
        self.entry.mark_set('insert', 'end')
        self.entry.focus_set()

    def _composer_clear(self):
        self.entry.delete('1.0', 'end')

    def _on_composer_return(self, event):
        self.submit()
        return 'break'

    def _insert_composer_newline(self, event):
        self.entry.insert('insert', '\n')
        return 'break'

    def _choose_folder(self):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 다음 메시지의 자료 폴더를 선택하세요.')
            return
        selected = filedialog.askdirectory(title='CTF 자료 폴더 선택')
        if selected:
            self._attach_path(selected)

    def _choose_file(self):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 다음 메시지의 파일을 선택하세요.')
            return
        selected = filedialog.askopenfilename(title='CTF 문제 파일 선택')
        if selected:
            self._attach_path(selected)

    def _choose_image(self):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 사진을 첨부하세요.')
            return
        selected = filedialog.askopenfilename(
            title='CTF 문제 사진 선택',
            filetypes=[('사진', '*.png *.jpg *.jpeg *.gif *.webp'), ('모든 파일', '*.*')])
        if selected:
            self._attach_image(selected)

    def _choose_reference(self):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 참고 문서를 첨부하세요.')
            return
        selected = filedialog.askopenfilename(
            title='CTF 참고 PDF·텍스트 선택',
            filetypes=[('참고 문서', '*.pdf *.txt *.md *.rst'), ('모든 파일', '*.*')])
        if selected:
            self._attach_reference(selected)

    def _attach_reference(self, selected):
        path = Path(selected).expanduser()
        if not path.is_file() or path.suffix.lower() not in {'.pdf', '.txt', '.md', '.rst'}:
            self.append('참고 문서는 PDF, TXT, Markdown, RST 파일만 선택하세요.')
            return
        resolved = str(path.resolve())
        if resolved in self.reference_paths:
            return
        if len(self.reference_paths) >= 2:
            self.append('참고 문서는 최대 2개까지 첨부할 수 있습니다.')
            return
        self.reference_paths.append(resolved)
        self._render_reference_chips()
        self.append('참고 문서를 첨부했습니다: ' + resolved)

    def _detach_reference(self, selected):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 참고 문서를 해제하세요.')
            return
        self.reference_paths.remove(selected)
        self._render_reference_chips()

    def _render_reference_chips(self):
        for child in self.reference_row.winfo_children():
            child.destroy()
        self.reference_row.pack_forget()
        for path in self.reference_paths:
            chip = tk.Frame(self.reference_row, bg='#f4f0fb')
            name = Path(path).name
            tk.Label(chip, text='참고 · ' + (name[:30] + '…' if len(name) > 31 else name),
                     bg='#f4f0fb', fg='#654483', font=('맑은 고딕', 9),
                     padx=8, pady=4).pack(side='left')
            tk.Button(chip, text='×', command=lambda item=path: self._detach_reference(item),
                      bg='#f4f0fb', fg='#654483', relief='flat', bd=0,
                      cursor='hand2').pack(side='left', padx=(0, 4))
            chip.pack(side='left', padx=(0, 4))
        if self.reference_paths:
            self.reference_row.pack(anchor='w', pady=(0, 4))

    def _attach_path(self, selected):
        path = Path(selected).expanduser()
        if not path.is_file() and not path.is_dir():
            self.append('자료 파일 또는 폴더를 찾을 수 없습니다.')
            return
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
            self._attach_image(path)
            return
        self.selected_folder = str(path.resolve())
        kind = '파일' if path.is_file() else '폴더'
        display_name = path.name if len(path.name) <= 36 else path.name[:33] + '…'
        self.folder_label.set('자료 ' + kind + '  ·  ' + display_name)
        self.folder_chip.pack(anchor='w', pady=(0, 4))
        self.append('자료 ' + kind + '을 첨부했습니다: ' + self.selected_folder)

    def _attach_image(self, selected):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 사진을 첨부하세요.')
            return
        path = Path(selected).expanduser()
        if path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file() or path.is_symlink():
            self.append('PNG, JPEG, GIF, WebP 사진 파일을 선택하세요. 링크 파일은 읽지 않습니다.')
            return
        path = path.resolve()
        if str(path) in self.image_paths:
            self.append('이미 첨부된 사진입니다.')
            return
        if len(self.image_paths) >= 2:
            self.append('사진은 한 작업에 최대 2장까지 첨부할 수 있습니다.')
            return
        try:
            size = path.stat().st_size
            if not 0 < size <= MAX_IMAGE_BYTES:
                raise ValueError('사진은 장당 8 MiB 이하로 선택하세요.')
            from PIL import Image, ImageTk
            with Image.open(path) as opened:
                if opened.format not in ('PNG', 'JPEG', 'GIF', 'WEBP'):
                    raise ValueError('PNG, JPEG, GIF, WebP 사진만 지원합니다.')
                if opened.width * opened.height > MAX_IMAGE_PIXELS:
                    raise ValueError('사진은 2천만 화소 이하로 선택하세요.')
                opened.thumbnail((48, 48), Image.Resampling.LANCZOS)
                thumb = ImageTk.PhotoImage(opened.convert('RGBA'), master=self)
        except Exception as exc:
            self.append('사진 첨부 오류: ' + str(exc))
            return
        self.image_paths.append(str(path))
        self._image_previews[str(path)] = thumb
        self._render_image_chips()
        self.append('사진을 첨부했습니다: ' + path.name)

    def _render_image_chips(self):
        for child in self.image_row.winfo_children():
            child.destroy()
        self.image_row.pack_forget()
        for path in self.image_paths:
            chip = tk.Frame(self.image_row, bg='#e6f3f5')
            chip.pack(side='left', padx=(0, 5))
            tk.Label(chip, image=self._image_previews[path], bg='#e6f3f5',
                     bd=0).pack(side='left', padx=(4, 3), pady=3)
            name = Path(path).name
            tk.Label(chip, text='사진 · ' + (name[:12] + '…' if len(name) > 13 else name),
                     bg='#e6f3f5', fg='#176073', font=('맑은 고딕', 9)).pack(side='left')
            tk.Button(chip, text='×', command=lambda selected=path: self._detach_image(selected),
                      bg='#e6f3f5', fg='#176073', relief='flat', bd=0,
                      cursor='hand2').pack(side='left', padx=(3, 4))
        if self.image_paths:
            self.image_row.pack(anchor='w', pady=(0, 4))

    def _detach_image(self, path):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 사진을 해제하세요.')
            return
        if path not in self.image_paths:
            return
        self.image_paths.remove(path)
        self._image_previews.pop(path, None)
        self._render_image_chips()
        if path in self._clipboard_image_paths:
            self._clipboard_image_paths.remove(path)
            Path(path).unlink(missing_ok=True)
        self.append('사진 첨부를 해제했습니다: ' + Path(path).name)

    def _on_composer_paste(self, event):
        """Attach an explicitly pasted clipboard picture; keep text paste native."""
        try:
            from PIL import Image, ImageGrab
            clip = ImageGrab.grabclipboard()
        except Exception:
            return None
        image_file = (Path(clip[0]) if isinstance(clip, list) and len(clip) == 1
                      and Path(clip[0]).suffix.lower() in IMAGE_SUFFIXES else None)
        if image_file is None and not isinstance(clip, Image.Image):
            return None
        if self.busy:
            self.append('현재 작업이 끝난 뒤 사진을 붙여넣으세요.')
            return 'break'
        if image_file is not None:
            self._attach_image(image_file)
            return 'break'
        if len(self.image_paths) >= 2 or clip.width * clip.height > MAX_IMAGE_PIXELS:
            self.append('사진은 최대 2장, 장당 2천만 화소까지 첨부할 수 있습니다.')
            return 'break'
        target = DATA / 'clipboard_images' / ('pasted-' + new_id() + '.png')
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            # Create a fresh image so clipboard metadata is not saved.
            clean = Image.new('RGB', clip.size)
            clean.paste(clip.convert('RGB'))
            clean.save(target, format='PNG')
            if target.stat().st_size > MAX_IMAGE_BYTES:
                raise ValueError('붙여넣은 사진이 8 MiB를 초과합니다.')
            self._clipboard_image_paths.add(str(target.resolve()))
            self._attach_image(target)
            if str(target.resolve()) not in self.image_paths:
                self._clipboard_image_paths.discard(str(target.resolve()))
                target.unlink(missing_ok=True)
        except Exception as exc:
            target.unlink(missing_ok=True)
            self.append('사진 붙여넣기 오류: ' + str(exc))
        return 'break'

    def _cleanup_clipboard_images(self):
        for path in tuple(self._clipboard_image_paths):
            if Path(path).name.startswith('pasted-') and Path(path).suffix == '.png':
                Path(path).unlink(missing_ok=True)
            self._clipboard_image_paths.discard(path)

    def _detach_folder(self):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 자료 폴더를 해제하세요.')
            return
        self.selected_folder = None
        self.folder_label.set('자료 폴더 없음')
        self.folder_chip.pack_forget()
        self.append('자료 폴더를 해제했습니다.')

    def _set_chat_target(self, target):
        self.chat_ctf_target = target
        if target:
            display_target = target if len(target) <= 40 else target[:37] + '…'
            self.chat_target_label.set('실습 대상  ·  ' + display_target)
            self.target_chip.pack(anchor='w', pady=(0, 4))
        else:
            self.chat_target_label.set('')
            self.target_chip.pack_forget()

    def _clear_chat_context(self):
        if self.busy:
            self.append('현재 작업이 끝난 뒤 새 작업을 시작하세요.')
            return
        try:
            with self.conversation.turn_lock():
                self.conversation.clear()
                self.ctf_context.clear()
                self.dialog_goal.clear()
        except (ChatConflictError, OSError, ValueError) as exc:
            self.append('새 작업 오류: ' + str(exc))
            return
        self.last_ctf_folder = None
        self._set_chat_target('')
        self._composer_clear()
        self.output.configure(state='normal')
        self.output.delete('1.0', 'end')
        self.output.configure(state='disabled')
        self.append('새 작업을 시작합니다. 첨부 자료와 사진은 유지됩니다.')
        self._refresh_goal_panel()
        self.entry.focus_set()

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
        self._composer_clear()
        self.entry.pack_forget()
        self.secret_entry.pack(fill='x')
        self.secret_entry.focus_set()
        self.status.set('최초 설정: TypeSafe API 키 입력')
        self.append('TypeSafe API 키를 같은 입력칸에 넣고 Enter를 누르세요. Windows 사용자 계정으로 암호화해 저장합니다. /취소로 나갈 수 있습니다.')

    def submit(self, event=None):
        value = (self.secret_entry.get().strip() if self.secret_mode
                 else self._composer_text())
        if not value:
            return
        if not self.secret_mode and value.split(maxsplit=1)[0] in ('/ctf', '/드림핵', '/계속'):
            value = ' '.join(value.split())
        if self.secret_mode:
            if value != '/취소':
                try:
                    save_key(DATA, value)
                    self.key = value
                except Exception as exc:
                    self.append('키 저장 실패: ' + str(exc))
                    return
            self.secret_mode = False
            self.secret_entry.delete(0, 'end')
            self.secret_entry.pack_forget()
            self.entry.pack(fill='x')
            self.entry.focus_set()
            self.status.set('준비됨')
            return
        if value in ('/중지', '/stop', '중지'):
            self.stop_event.set()
            self._composer_clear()
            self.status.set('중지 요청됨')
            return
        if self.busy:
            self.append('이미 실행 중입니다. F8로 중지한 뒤 새 목표를 입력하세요.')
            return
        if value == '/새대화':
            self._clear_chat_context()
            return
        goal_active = (self.dialog_goal.snapshot()['status'] == 'active'
                       and not value.startswith('/'))
        if not value.startswith('/') and not goal_active:
            try:
                natural_ctf_target(value)
            except ValueError as exc:
                self.status.set('실습 주소 확인 필요')
                self.append('에이전트: ' + str(exc))
                return
        self._composer_clear()
        if value == '/폴더해제':
            self._detach_folder()
            return
        if value == '/폴더' or value.startswith('/폴더 '):
            if value.startswith('/폴더 '):
                self._attach_path(value[4:].strip().strip('"'))
            else:
                self._choose_folder()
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
                self.append('이 작업창에 후속 질문을 연결할 /ctf 또는 /드림핵 기록이 없습니다.')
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
        elif value == '/드림핵' or value.startswith('/드림핵 '):
            try:
                parse_dreamhack_command(value)
            except ValueError as exc:
                self._set_entry(value)
                self.status.set('문제 정보 확인 필요')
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
            self.append('지원 명령: /드림핵 <host:port> <문제내용> /ctf <IP> <문제내용> /계속 <추가 질문> /ignite <IP> /웹점검 <HTTPS URL> /무결성점검 <HTTPS URL> /폴더 [경로] /점검 /칼리점검 /로그 /중지')
            return
        self.busy = True
        self.stop_event.clear()
        self.status.set('연결 점검 중' if value in ('/점검', '/칼리점검') else '실행 중')
        if value not in ('/점검', '/칼리점검'):
            self.append('명령: ' + value)
        self.jobs.put((value, dict(self.settings), self.key,
                       self.selected_folder, self.chat_ctf_target, tuple(self.image_paths),
                       goal_active, tuple(self.reference_paths)))

    def close(self):
        if self.closing:
            return
        self.closing = True
        if self.dashboard_server:
            self.dashboard_server.should_exit = True
        self.stop_event.set()
        try:
            self.dialog_goal.pause()
        except OSError:
            pass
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
                goal, settings, key, selected_folder, chat_target, image_paths, dialog_turn, reference_paths = job
                budget = RunBudget(self.stop_event, settings['max_seconds'])
                folder = DATA / 'runs' / new_id()
                folder.mkdir(parents=True)
                log = lambda text: self.events.put(('log', text))
                result = None
                recorder = None
                try:
                    ctf_request = None
                    previous_ctf = None
                    retarget_ctf = False
                    dialog_execution_started = False
                    dialog_ctf = False
                    if dialog_turn:
                        dialog_state = self.dialog_goal.snapshot()
                        if dialog_state['status'] != 'active':
                            raise ValueError('대화 목표가 변경됐습니다. 현재 목표를 확인하세요.')
                        stated_dialog_target = natural_ctf_target(goal)
                        goal_dialog_target = natural_ctf_target(dialog_state['goal'])
                        dialog_ctf = bool(stated_dialog_target or goal_dialog_target)
                        if not dialog_ctf and not selected_folder and not image_paths:
                            planner = CodexPlanner(settings, log)
                            result = run_goal_dialog(
                                self.dialog_goal, self.conversation, planner, goal, folder,
                                self.stop_event, max_seconds=settings['max_seconds'],
                                on_reply=lambda reply: self.events.put(('chat_reply', reply)))
                            continue
                    planner = CodexPlanner(settings, log)
                    health = None
                    notepad_app = None
                    if (not dialog_turn and not goal.startswith('/') and not selected_folder
                            and not image_paths and ('메모장' in goal or 'notepad' in goal.casefold())):
                        candidates = [row for row in discover_apps() if row['app_id'] == 'notepad']
                        if candidates:
                            health = planner.diagnose(folder / 'diagnostics', budget)
                            resolved = planner.resolve_app(goal, candidates, folder / 'route', budget)
                            write_json(folder / 'route.accepted.json', resolved)
                            if resolved['app_id'] == 'notepad':
                                notepad_app = candidates[0]
                    if dialog_ctf:
                        chosen = stated_dialog_target or goal_dialog_target
                        if goal_dialog_target and goal != dialog_state['goal'] and self.last_ctf_folder:
                            previous_ctf = load_previous_session(self.last_ctf_folder)
                            if previous_ctf['target_kind'] != chosen[0]:
                                previous_ctf = None
                        target = chosen[1]
                        if previous_ctf and not stated_dialog_target:
                            target = previous_ctf['target_ip']
                        retarget_ctf = bool(previous_ctf and target != previous_ctf['target_ip'])
                        ctf_request = (chosen[0], target, goal)
                        if dialog_state['remaining_seconds'] is not None:
                            configured = settings.get('ctf_max_seconds', 0)
                            remaining = dialog_state['remaining_seconds']
                            settings['ctf_max_seconds'] = min(configured, remaining) if configured else remaining
                        self.dialog_goal.begin_turn(goal)
                        dialog_execution_started = True
                    elif dialog_turn and (selected_folder or image_paths):
                        self.dialog_goal.begin_turn(goal)
                        dialog_execution_started = True
                    elif goal.startswith('/ctf '):
                        target, problem = parse_ctf_command(goal)
                        ctf_request = ('tryhackme', target, problem)
                    elif goal.startswith('/드림핵 '):
                        target, problem = parse_dreamhack_command(goal)
                        ctf_request = ('dreamhack', target, problem)
                    elif goal.startswith('/계속 '):
                        previous_ctf = load_previous_session(self.last_ctf_folder)
                        if chat_target and previous_ctf['target_ip'] != chat_target:
                            raise ValueError('현재 채팅 대상과 이전 실행 기록의 주소가 다릅니다. 새 작업을 시작하세요.')
                        problem = goal[len('/계속 '):]
                        stated_target = natural_ctf_target(problem)
                        if stated_target and stated_target[0] != previous_ctf['target_kind']:
                            raise ValueError('이전 작업과 다른 CTF 유형입니다. 새 작업을 시작하세요.')
                        target = stated_target[1] if stated_target else previous_ctf['target_ip']
                        retarget_ctf = target != previous_ctf['target_ip']
                        ctf_request = (previous_ctf['target_kind'], target, problem)
                    elif not goal.startswith('/') and not notepad_app:
                        stated_target = natural_ctf_target(goal)
                        if chat_target or stated_target:
                            health = planner.diagnose(folder / 'diagnostics', budget)
                            intent = classify_followup(goal, planner, folder / 'intent', budget)
                        else:
                            intent = 'chat'
                        if intent == 'continue_ctf':
                            if stated_target:
                                ctf_request = stated_target
                                if self.last_ctf_folder is not None:
                                    candidate_previous = load_previous_session(self.last_ctf_folder)
                                    if candidate_previous['target_kind'] == stated_target[0]:
                                        if chat_target and candidate_previous['target_ip'] != chat_target:
                                            raise ValueError('현재 채팅 대상과 이전 실행 기록의 주소가 다릅니다.')
                                        previous_ctf = candidate_previous
                                        retarget_ctf = stated_target[1] != previous_ctf['target_ip']
                            elif self.last_ctf_folder is not None:
                                previous_ctf = load_previous_session(self.last_ctf_folder)
                                if chat_target and previous_ctf['target_ip'] != chat_target:
                                    raise ValueError('현재 채팅 대상과 이전 실행 기록의 주소가 다릅니다.')
                                ctf_request = (previous_ctf['target_kind'],
                                               previous_ctf['target_ip'], goal)
                            else:
                                raise ValueError('이어갈 CTF 실행 기록이나 현재 실습 주소가 없습니다.')
                    if ctf_request and (previous_ctf is None or retarget_ctf):
                        # A new explicit target supersedes the old binding even
                        # when its SSH probe later fails.
                        self.ctf_context.clear()
                        self.last_ctf_folder = None
                        self.events.put(('ctf_context', ''))
                    if ctf_request or goal.startswith('/ignite '):
                        budget = RunBudget(self.stop_event,
                            settings.get('ctf_max_seconds', 0) or None,
                            timeout_message='CTF 실행 시간 제한에 도달했습니다.')
                    elif dialog_execution_started:
                        budget = RunBudget(self.stop_event, dialog_state['remaining_seconds'],
                            timeout_message='설정한 대화 시간이 끝났습니다.')
                    if (not goal.startswith('/') and ctf_request is None and not notepad_app
                            and not selected_folder and not image_paths):
                        if health is None:
                            planner.diagnose(folder / 'diagnostics', budget)
                        with self.conversation.turn_lock(), remember_cancelled_chat(self.dialog_goal, goal):
                            reply, thread_id = answer_chat_turn(
                                goal, self.conversation.messages, {}, planner, folder / 'chat',
                                budget, thread_id=self.conversation.thread_id)
                            self.conversation.add_turn(goal, reply, thread_id=thread_id)
                        result = {'status': 'answered', 'reason': reply}
                        continue
                    try:
                        material_root = selected_folder or (image_paths[0] if image_paths else None)
                        category = infer_category(material_root,
                            ' '.join(previous_ctf['problems']) + ' ' + goal if previous_ctf else goal)
                        if ctf_request:
                            dashboard_target = ctf_request[1]
                        elif goal.startswith('/ignite '):
                            dashboard_target = target_ip(goal.split()[1])
                        else:
                            dashboard_target = material_root or 'authorized-lab'
                        if ctf_request or goal.startswith('/ignite '):
                            dashboard_seconds = settings.get('ctf_max_seconds', 0)
                        elif dialog_execution_started:
                            dashboard_seconds = dialog_state['remaining_seconds'] or 0
                        else:
                            dashboard_seconds = settings['max_seconds']
                        recorder = DashboardRecorder(goal, category,
                            dashboard_target, dashboard_seconds, log,
                            run_id=folder.name)
                    except Exception as exc:
                        log('대시보드 세션을 만들지 못했습니다: ' + str(exc))
                    planner.observer = recorder
                    if recorder:
                        recorder.emit('decision', 'success', '작업 접수', 'system')
                    knowledge = (recorder.knowledge(goal, category)
                                 if recorder and goal not in ('/점검', '/칼리점검') else [])

                    def probe_kali(transport):
                        with observed_phase(recorder, 'analysis', 'Kali SSH 연결 점검', 'kali'):
                            return transport.probe(folder / 'ssh-probe', budget)

                    if goal == '/칼리점검':
                        probe = probe_kali(SSHTransport(settings))
                        log('Kali: ' + probe['user'] + ' · ' + probe['home'] + ' · ' + probe['system'])
                        result = {'status': 'checked', 'reason': 'Kali SSH 키 인증과 Python 3 실행 확인 완료. 모델은 호출하지 않았습니다.'}
                        continue
                    if goal.startswith('/웹점검 '):
                        url = target_url(goal.split()[1])
                        transport = SSHTransport(settings)
                        vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                        if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                            transport.wait_ready(budget)
                        probe_kali(transport)
                        with attempted(recorder, 'kali', '웹 점검 수행', kind='analysis'):
                            result = WebAudit(url, settings, budget, folder, log, transport).run()
                        emit(recorder, 'result', 'success' if result['status'] == 'completed' else 'blocked',
                             '웹 점검 결과', 'kali', reason=result['reason'][:2000])
                        continue
                    if goal.startswith('/무결성점검 '):
                        url = target_url(goal.split()[1])
                        transport = SSHTransport(settings)
                        vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                        if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                            transport.wait_ready(budget)
                        probe_kali(transport)
                        with attempted(recorder, 'kali', '무결성 점검 수행', kind='analysis'):
                            result = WebIntegrity(url, settings, budget, folder, log, transport).run()
                        emit(recorder, 'result', 'success' if result['status'] == 'completed' else 'blocked',
                             '무결성 점검 결과', 'kali', reason=result['reason'][:2000])
                        continue
                    if health is None:
                        log('Codex CLI 연결을 확인합니다.')
                        with observed_phase(recorder, 'analysis', 'Codex CLI 설치·로그인 점검', 'codex'):
                            health = planner.diagnose(folder / 'diagnostics', budget)
                    if ctf_request:
                        kind, target, problem = ctf_request
                        transport = SSHTransport(settings)
                        vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                        if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                            transport.wait_ready(budget)
                        probe_kali(transport)
                        result = CtfAgent(target, problem, planner, settings, budget, folder, log,
                                          previous=previous_ctf, observer=recorder,
                                          knowledge=knowledge, target_kind=kind,
                                          allow_target_change=retarget_ctf,
                                          attachment_root=selected_folder,
                                          image_paths=image_paths,
                                          reference_paths=reference_paths).run()
                        continue
                    if goal.startswith('/ignite '):
                        ip = target_ip(goal.split()[1])
                        transport = SSHTransport(settings)
                        vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                        if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                            transport.wait_ready(budget)
                        probe_kali(transport)
                        result = IgniteAgent(ip, planner, settings, budget, folder, log, observer=recorder).run()
                        continue
                    if (selected_folder or image_paths) and goal not in ('/점검', '/칼리점검'):
                        def connect_kali():
                            transport = SSHTransport(settings)
                            vm = next((row for row in discover_apps() if row['app_id'] == 'kali_vm'), None)
                            if vm and ensure_kali_running(vm, settings, folder / 'launch', budget, log):
                                transport.wait_ready(budget)
                            return transport
                        result = FolderAgent(selected_folder or image_paths[0], planner, connect_kali, budget,
                                             folder, settings, log, observer=recorder,
                                             knowledge=knowledge,
                                             image_paths=image_paths).run(goal)
                        continue
                    if goal == '/점검':
                        with observed_phase(recorder, 'analysis', 'Windows 지원 앱 조회', 'windows'):
                            apps = discover_apps()
                        log('Codex: ' + health['version'])
                        log('찾은 앱: ' + ', '.join(app['app_id'] for app in apps))
                        log('Jev 키: ' + ('등록됨' if key else '미등록'))
                        result = {'status': 'checked', 'reason': '로컬 설치·로그인 상태 점검 완료. 모델을 호출하거나 화면을 클릭하지 않았습니다.'}
                    else:
                        app = notepad_app
                        if app is None:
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
                            result = GuestAgent(transport, planner, budget, folder, settings, log,
                                                observer=recorder).run(goal)
                            continue
                        if not key:
                            result = {'status': 'needs_user', 'reason': '화면 조작에는 Jev 키가 필요합니다. /키설정 후 목표를 다시 입력하세요.'}
                            continue
                        with observed_phase(recorder, 'analysis', 'Windows 앱 실행 준비', 'windows'):
                            app = prepare_app(app, settings, folder / 'launch', budget, process_windows, log)
                        desktop = WindowsDesktop(app['processes'], window_title_scope=app.get('vm_name', ''))
                        agent = Agent(desktop, Jev(key, settings['jev_model'], budget), planner,
                                      budget, folder, log, app['processes'], settings, observer=recorder)
                        result = agent.run(goal)
                except BudgetExpired as exc:
                    result = {'status': 'timeout', 'reason': str(exc)}
                except InterruptedError as exc:
                    result = {'status': 'stopped', 'reason': str(exc)}
                except CyberAccessRestricted as exc:
                    result = {'status': 'access_restricted', 'reason': str(exc)}
                except Exception as exc:
                    result = {'status': 'error', 'reason': str(exc)}
                    if recorder:
                        recorder.emit('error', 'failed', '실행 오류', 'system',
                                      error_type=type(exc).__name__, reason=str(exc)[:2000])
                finally:
                    if result is None:
                        result = {'status': 'error', 'reason': '결과를 얻지 못했습니다.'}
                    if dialog_execution_started:
                        try:
                            if (result['status'] == 'completed'
                                    and (result.get('platform_verified') is True
                                         or not dialog_ctf and not result.get('answer_candidate'))):
                                self.dialog_goal.finish_turn(completed=True)
                            elif result['status'] in ('stopped', 'timeout', 'paused', 'error', 'access_restricted'):
                                self.dialog_goal.pause()
                            else:
                                self.dialog_goal.finish_turn(completed=False)
                        except (ValueError, OSError) as exc:
                            log('대화 목표 상태를 갱신하지 못했습니다: ' + str(exc))
                    result['folder'] = str(folder)
                    write_json(folder / 'result.json', result)
                    if (ctf_request
                            and any((folder / name).is_file() for name in ('ctf-session.json', 'dreamhack-session.json'))):
                        try:
                            self.ctf_context.bind(folder)
                            self.last_ctf_folder = folder
                            self.events.put(('ctf_context', ctf_request[1]))
                            turn = legacy_chat_turn(folder)
                            if turn:
                                with self.conversation.turn_lock():
                                    self.conversation.add_turn(goal, turn[1])
                        except (ChatConflictError, OSError, ValueError) as exc:
                            log('CTF 실행 요약을 대화에 저장하지 못했습니다: ' + str(exc))
                    if recorder:
                        if result.get('answer_candidate'):
                            recorder.candidate(result['answer_candidate'], result.get('evidence', []))
                        recorder.finish(result)
                    self.events.put(('result', result))
        except Exception as exc:
            self.events.put(('log', '작업 스레드 오류: ' + str(exc)))
        finally:
            comtypes.CoUninitialize()
            self.events.put(('worker_closed', None))

    def poll(self):
        if time.monotonic() - self._last_goal_render >= 1:
            self._last_goal_render = time.monotonic()
            try:
                self._refresh_goal_panel()
            except OSError:
                pass
        try:
            from dashboard import app as dashboard_api
            dashboard_api.control_state.update(selected_folder=self.selected_folder or '',
                                               selected_kind=('file' if self.selected_folder and Path(self.selected_folder).is_file()
                                                              else 'folder' if self.selected_folder else ''),
                                               image_names=[Path(path).name for path in self.image_paths],
                                               reference_names=[Path(path).name for path in self.reference_paths],
                                               ctf_target=self.chat_ctf_target,
                                               chat_messages=self.conversation.messages,
                                               goal_dialog=self.dialog_goal.snapshot(),
                                               busy=self.busy)
            while True:
                action, goal = self.dashboard_controls.get_nowait()
                if action == 'stop':
                    self._stop_now()
                elif action == 'select_folder':
                    self._choose_folder()
                elif action == 'select_file':
                    self._choose_file()
                elif action == 'select_image':
                    self._choose_image()
                elif action == 'select_reference':
                    self._choose_reference()
                elif action == 'start':
                    self._composer_set(goal)
                    self.submit()
                elif action == 'start_import':
                    if self.busy:
                        self.append('현재 작업이 끝난 뒤 가져온 문제를 다시 시작하세요.')
                        continue
                    try:
                        if not isinstance(goal, dict):
                            raise ValueError('가져온 문제의 시작 요청이 올바르지 않습니다.')
                        import_id = goal.get('import_id')
                        command = goal.get('goal')
                        if not isinstance(import_id, str) or not isinstance(command, str):
                            raise ValueError('가져온 문제의 시작 정보가 없습니다.')
                        target, _ = parse_dreamhack_command(command)
                        imported = dashboard_api.resolve_import_artifact(import_id)
                        if imported['target'] != target:
                            raise ValueError('저장한 문제와 실행 주소가 다릅니다. 현재 Host:Port를 확인하세요.')
                        selected = imported['path']
                        if selected and Path(selected).suffix.lower() in IMAGE_SUFFIXES:
                            if (str(Path(selected).resolve()) not in self.image_paths
                                    and len(self.image_paths) >= 2):
                                raise ValueError('사진 첨부가 이미 2개입니다. 하나를 제거하고 다시 시작하세요.')
                        if self.selected_folder:
                            self._detach_folder()
                        if selected:
                            self._attach_path(selected)
                            resolved = str(Path(selected).resolve())
                            if (Path(selected).suffix.lower() in IMAGE_SUFFIXES
                                    and resolved not in self.image_paths):
                                raise ValueError('가져온 사진을 첨부하지 못했습니다.')
                            if (Path(selected).suffix.lower() not in IMAGE_SUFFIXES
                                    and self.selected_folder != resolved):
                                raise ValueError('가져온 문제 파일을 첨부하지 못했습니다.')
                        self._composer_set(command)
                        self.submit()
                    except (ValueError, OSError, KeyError) as exc:
                        self.append('가져온 문제 시작 오류: ' + str(exc))
                elif action == 'dialog_start':
                    self._composer_set(goal['goal'])
                    self._start_dialog_goal(goal['mode'], goal['minutes'])
                elif action == 'dialog_pause':
                    self._pause_dialog_goal()
                elif action == 'dialog_resume':
                    self._resume_dialog_goal(goal['goal'],
                                             goal['minutes'] * 60 if goal['minutes'] is not None else None)
                elif action == 'dialog_end':
                    self._end_dialog_goal()
        except queue.Empty:
            pass
        except ImportError:
            pass
        if self.busy and ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000:
            self.stop_event.set()
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'ctf_context':
                    self._set_chat_target(value)
                elif kind == 'chat_reply':
                    self.append('에이전트: ' + value)
                elif kind == 'log':
                    self.append(value)
                    self.status.set(value[:90])
                elif kind == 'result':
                    self.busy = False
                    self.append('에이전트: ' + value['reason'])
                    if value.get('marker'):
                        self.append('관리자 확인용 표식: ' + value['marker'] + ' · 행 ID: ' + value['record_id'])
                    if value.get('flags'):
                        self.append('user 후보: ' + value['flags']['user'])
                        self.append('root 후보: ' + value['flags']['root'])
                        self.append('TryHackMe 정답 제출은 직접 확인하세요.')
                    if value.get('answer_candidate'):
                        self.append('답 후보: ' + value['answer_candidate'])
                        self.append('문제 플랫폼의 채점 결과를 확인하세요.')
                    self.append('기록: ' + value['folder'])
                    self.status.set({'completed': ('검증 완료' if value.get('platform_verified') is True
                                                     else '후보 확인 · 채점 대기' if value.get('answer_candidate')
                                                     else '완료'), 'answered': '대화 중',
                                     'checked': '점검 완료', 'stopped': '중지됨',
                                     'timeout': '시간 종료', 'error': '오류', 'needs_user': '추가 확인 필요',
                                     'paused': '일시 중지', 'access_restricted': '접근 제한'}.get(value['status'], value['status']))
                    self._refresh_goal_panel()
                elif kind == 'worker_closed':
                    if self.closing:
                        self._cleanup_clipboard_images()
                        self.destroy()
                        return
                    self.busy = False
                    self.status.set('실행 스레드 종료됨 — 프로그램을 다시 시작하세요.')
        except queue.Empty:
            pass
        self.after(100, self.poll)


if __name__ == '__main__':
    App().mainloop()
