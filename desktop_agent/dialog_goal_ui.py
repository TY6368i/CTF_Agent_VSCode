"""Tk controls for the current conversation goal."""

import tkinter as tk
from tkinter import ttk


class DialogGoalPanel(tk.Frame):
    """Use the main message composer for the goal; callbacks own its lifecycle."""

    _labels = {'active': '진행 중', 'paused': '일시정지', 'expired': '시간 종료',
               'completed': '달성', 'ended': '종료'}

    def __init__(self, parent, *, on_start, on_pause, on_resume, on_end):
        super().__init__(parent, bg='white')
        self._on_start = on_start
        self._on_resume = on_resume
        self._state = 'idle'
        self._restore_key = None
        self._layout_key = None
        self._summary_value = ''
        self.mode = tk.StringVar(self, value='goal')
        self.minutes = tk.StringVar(self, value='20')
        self._status = tk.StringVar(self)
        self.minutes.trace_add('write', self._clear_validation)
        self.mode.trace_add('write', self._clear_validation)
        font = ('맑은 고딕', 9)
        self.columnconfigure(1, weight=1)
        tk.Label(self, text='대화 목표', bg='white', fg='#153c53',
                 anchor='w', font=(*font, 'bold')).grid(row=0, column=0, sticky='w')
        self.summary = tk.Label(self, textvariable=self._status, width=1, anchor='w',
                                font=font, bg='white', fg='#4d6979')
        self.summary.grid(row=0, column=1, padx=(8, 0), sticky='ew')
        controls = tk.Frame(self, bg='white')
        controls.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(1, 2))
        self.goal_option, self.time_option = [
            tk.Radiobutton(controls, variable=self.mode, value=value, text=text,
                           font=font, bg='white', activebackground='white',
                           fg='#173e55', highlightthickness=0, bd=0, padx=1,
                           command=self._update_minutes)
            for value, text in [('goal', '목표 달성까지'), ('timed', '시간 지정')]
        ]
        self.minute_entry = ttk.Entry(controls, textvariable=self.minutes, width=3,
                                      justify='right', font=font)
        self.unit = tk.Label(controls, text='분', bg='white', fg='#4d6979', font=font)
        button_options = dict(font=font, relief='flat', bd=0, padx=7, pady=3,
                              cursor='hand2', bg='#e6f2f6', fg='#12435b',
                              activebackground='#c9e5ee')
        self.start_button = tk.Button(controls, text='메시지로 시작', command=self._start,
                                      **button_options)
        self.pause_button = tk.Button(controls, text='일시정지', command=on_pause,
                                      **button_options)
        self.resume_button = tk.Button(controls, text='이어서 대화', command=self._resume,
                                       **button_options)
        self.end_button = tk.Button(controls, text='목표 종료', command=on_end,
                                    **button_options)
        self._widgets = (self.goal_option, self.time_option, self.minute_entry, self.unit,
                         self.start_button, self.resume_button, self.pause_button, self.end_button)
        self.render()

    def duration_seconds(self):
        if self.mode.get() == 'goal':
            return None
        raw = self.minutes.get().strip()
        if not raw.isascii() or not raw.isdigit() or len(raw) > 2 or not 1 <= int(raw) <= 20:
            raise ValueError('시간을 1~20분으로 입력하세요.')
        return int(raw) * 60

    def _update_minutes(self):
        enabled = self.mode.get() == 'timed' and self._state in ('idle', 'expired')
        self.minute_entry.configure(state='normal' if enabled else 'disabled')

    def _clear_validation(self, *_):
        self._status.set(self._summary_value)

    def _start(self):
        try:
            duration = self.duration_seconds()
        except ValueError as exc:
            self._status.set(str(exc))
            self.minute_entry.focus_set()
            return
        self._on_start(self.mode.get(), duration // 60 if duration else None)

    def _resume(self):
        if self._state == 'expired':
            try:
                self.duration_seconds()
            except ValueError as exc:
                self._status.set(str(exc))
                self.minute_entry.focus_set()
                return
        self._on_resume()

    def render(self, state='idle', goal='', remaining_seconds=None, busy=False,
               *, mode=None, seconds=None):
        """Display persisted state. Editing a new time survives clock refreshes."""
        restore_key = (goal, mode, seconds)
        if restore_key != self._restore_key:
            self._restore_key = restore_key
            if mode in ('goal', 'timed'):
                self.mode.set(mode)
            if mode == 'timed' and seconds:
                self.minutes.set(str(max(1, (int(seconds) + 59) // 60)))
        self._state = state
        summary = self._labels.get(state, '')
        if state == 'active' and not busy:
            summary = '다음 메시지 대기'
        if remaining_seconds is not None and state in ('active', 'paused'):
            minutes, sec = divmod(max(0, int(remaining_seconds)), 60)
            summary += f' · 남은 시간 {minutes}:{sec:02d}'
        if goal:
            summary += ' · ' + ' '.join(goal.split())[:160]
        if self._summary_value != summary:
            self._summary_value = summary
            self._status.set(summary)
        if self._layout_key == (state, busy):
            return
        self._layout_key = state, busy
        for widget in self._widgets:
            widget.pack_forget()
        if state == 'idle':
            visible = (self.goal_option, self.time_option, self.minute_entry, self.unit,
                       self.start_button)
        elif state == 'expired':
            visible = (self.minute_entry, self.unit, self.resume_button, self.end_button)
        elif state == 'active':
            visible = (self.resume_button, self.pause_button, self.end_button)
        elif state == 'paused':
            visible = (self.resume_button, self.end_button)
        else:
            visible = (self.end_button,)
        self._update_minutes()
        self.start_button.configure(state='disabled' if busy else 'normal')
        self.resume_button.configure(text='시간 연장' if state == 'expired' else '이어서 대화',
                                     state='disabled' if busy else 'normal')
        self.end_button.configure(text='닫기' if state in ('ended', 'completed') else '목표 종료',
                                  state='disabled' if busy else 'normal')
        for widget in visible:
            widget.pack(side='left', padx=(0, 4))
