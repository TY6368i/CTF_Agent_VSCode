"""Windows KakaoTalk UI inspector and guided self-chat demo. No AI API."""
import sys
if sys.platform != "win32":
    raise SystemExit("Windows 10/11 PC에서 실행해 주세요.")

import ctypes
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    ctypes.windll.user32.SetProcessDPIAware()

import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import math
from collections import deque
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import comtypes
import psutil
import win32api
import win32con
import win32gui
import win32process
from pywinauto import Desktop, mouse, keyboard
from pywinauto.win32structures import RECT
from PIL import Image, ImageGrab, ImageChops, ImageStat


def root_handle(hwnd):
    return win32gui.GetAncestor(hwnd, win32con.GA_ROOT)


def identity(hwnd):
    if not win32gui.IsWindow(hwnd):
        raise RuntimeError("창이 닫혔습니다. 창 목록을 다시 읽어 주세요.")
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    proc = psutil.Process(pid)
    if proc.name().lower() != "kakaotalk.exe":
        raise RuntimeError("KakaoTalk.exe의 창만 조작할 수 있습니다.")
    return {"hwnd": hwnd, "pid": pid, "created": proc.create_time(),
            "title": win32gui.GetWindowText(hwnd)}


def check_identity(expected):
    if identity(expected["hwnd"]) != expected:
        raise RuntimeError("창의 제목 또는 실행 상태가 바뀌었습니다. 다시 선택해 주세요.")


def focus_window(expected):
    check_identity(expected)
    hwnd = expected["hwnd"]
    w = Desktop(backend="win32").window(handle=hwnd).wrapper_object()
    if win32gui.IsIconic(hwnd):
        w.restore()
    w.set_focus()
    time.sleep(0.25)
    if root_handle(win32gui.GetForegroundWindow()) != hwnd:
        raise RuntimeError("대상 창을 활성화하지 못했습니다. 카카오톡 창을 직접 열어 주세요.")
    return w


def ensure_foreground(expected):
    check_identity(expected)
    if root_handle(win32gui.GetForegroundWindow()) != expected["hwnd"]:
        raise RuntimeError("입력 대상 창이 바뀌어 중단했습니다.")


def safe(call, default=""):
    try:
        return call()
    except Exception:
        return default


def window_size(item):
    left, top, right, bottom = item["rect"]
    return max(0, right-left), max(0, bottom-top)


def window_rank(item):
    width, height = window_size(item)
    return (bool(item.get("minimized", False)), -(width*height), item["hwnd"])


def window_label(item):
    width, height = window_size(item)
    hint = "최소화" if item.get("minimized") else ("작은 창" if height < 180 else "창")
    return f"{item['title'] or '(제목 없음)'} | {width}×{height} | {hint} | HWND {item['hwnd']}"


def ocr_rows(payload, origin, original_size, resized_size):
    """Convert OCR pixels back into physical screen coordinates without guessing text."""
    if abs(float(payload.get("angle") or 0)) > 1:
        raise RuntimeError("글자 방향이 기울어져 좌표를 확정할 수 없습니다. 창을 바로 놓고 다시 읽어 주세요.")
    width, height = original_size
    sx, sy = width/resized_size[0], height/resized_size[1]
    rows = []
    for line in payload.get("lines", []):
        words = []
        for word in line.get("words", []):
            if not word.get("text", "").strip():
                continue
            left = max(0, math.floor(float(word["x"])*sx))
            top = max(0, math.floor(float(word["y"])*sy))
            right = min(width, math.ceil((float(word["x"])+float(word["width"]))*sx))
            bottom = min(height, math.ceil((float(word["y"])+float(word["height"]))*sy))
            if right > left and bottom > top:
                words.append((word["text"], [left, top, right, bottom]))
        if not words:
            continue
        parent = ""
        if len(words) > 1:
            bounds = [min(w[1][0] for w in words), min(w[1][1] for w in words),
                      max(w[1][2] for w in words), max(w[1][3] for w in words)]
            parent = f"o{len(rows)}"
            rows.append({"id": parent, "parent": "", "name": line["text"], "local_rect": bounds, "type": "OCRLine"})
        for text, bounds in words:
            rows.append({"id": f"o{len(rows)}", "parent": parent, "name": text,
                         "local_rect": bounds, "type": "OCRWord"})
    for row in rows:
        left, top, right, bottom = row["local_rect"]
        row.update({"rect": [origin[0]+left, origin[1]+top, origin[0]+right, origin[1]+bottom],
                    "class": "Windows OCR", "automation_id": "", "enabled": "미확인",
                    "visible": True, "source": "ocr", "depth": 1 if row["parent"] else 0})
    return rows


def moved_ocr_rect(local_rect, old_size, current_rect):
    left, top, right, bottom = current_rect
    if (right-left, bottom-top) != tuple(old_size):
        raise RuntimeError("OCR 이후 창 크기가 바뀌었습니다. 글자 읽기를 다시 눌러 주세요.")
    x1, y1, x2, y2 = local_rect
    return (left+x1, top+y1, left+x2, top+y2)


class Engine:
    """All UIA objects live on a single COM-initialized worker thread."""
    def __init__(self):
        self.elements = {}
        self.snapshot = None
        self.room = None
        self.input_target = None
        self.typed = False
        self.ocr_elements = {}
        self.ocr_image = None

    def windows(self):
        result = []
        def collect(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                try:
                    item = identity(hwnd)
                    item["rect"] = list(win32gui.GetWindowRect(hwnd))
                    item["class"] = win32gui.GetClassName(hwnd)
                    item["minimized"] = bool(win32gui.IsIconic(hwnd))
                    result.append(item)
                except Exception:
                    pass
        win32gui.EnumWindows(collect, None)
        return sorted(result, key=window_rank)

    def pick_window(self):
        point = win32api.GetCursorPos()
        hwnd = root_handle(win32gui.WindowFromPoint(point))
        identity(hwnd)
        items = self.windows()
        if not any(item["hwnd"] == hwnd for item in items):
            raise RuntimeError("마우스 아래 창을 찾지 못했습니다. 다시 시도해 주세요.")
        return {"items": items, "hwnd": hwnd}

    def outline_window(self, hwnd):
        expected = identity(hwnd)
        window = focus_window(expected)
        window.draw_outline(colour="red", thickness=3)
        return "선택한 창 전체의 테두리를 표시했습니다. 광고가 아닌 카카오톡 본체인지 확인하세요."

    def inspect(self, hwnd, backend):
        self.elements = {}
        self.ocr_elements = {}
        self.ocr_image = None
        if backend == "ocr":
            return self.inspect_ocr(hwnd)
        expected = identity(hwnd)
        focus_window(expected)
        window = Desktop(backend=backend).window(handle=hwnd).wrapper_object()
        self.elements = {}
        rows, pending = [], deque([(window, 0, "")])
        started = time.monotonic()
        errors = 0
        while pending and len(rows) < 400 and time.monotonic() - started < 12:
            element, depth, parent = pending.popleft()
            key = f"e{len(rows)}"
            try:
                rect = element.rectangle()
                info = element.element_info
                row = {"id": key, "parent": parent, "depth": depth,
                       "name": safe(element.window_text),
                       "type": safe(lambda: info.control_type),
                       "class": safe(element.class_name),
                       "automation_id": safe(lambda: info.automation_id),
                       "rect": [rect.left, rect.top, rect.right, rect.bottom],
                       "enabled": safe(element.is_enabled, False),
                       "visible": safe(element.is_visible, False)}
                rows.append(row)
                self.elements[key] = (element, row, expected)
                if depth < 6:
                    pending.extend((child, depth + 1, key) for child in element.children())
            except Exception:
                errors += 1
        self.snapshot = {"window": expected, "backend": backend, "elements": rows,
                         "limits": "최대 400개 / 깊이 6 / 탐색 루프 12초. 개별 OS 호출은 더 걸릴 수 있음",
                         "truncated": bool(pending), "read_errors": errors}
        return self.snapshot

    def inspect_ocr(self, hwnd):
        expected = identity(hwnd)
        focus_window(expected)
        bounds = win32gui.GetWindowRect(hwnd)
        left, top, right, bottom = bounds
        vx, vy = win32api.GetSystemMetrics(76), win32api.GetSystemMetrics(77)
        vw, vh = win32api.GetSystemMetrics(78), win32api.GetSystemMetrics(79)
        if left < vx or top < vy or right > vx+vw or bottom > vy+vh:
            raise RuntimeError("카카오톡 창 전체가 모니터 안에 보이도록 옮긴 뒤 다시 읽어 주세요.")
        ensure_foreground(expected)
        capture = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
        if min(capture.size) < 1:
            raise RuntimeError("화면을 캡처하지 못했습니다.")
        scale = min(2.0, 2000/max(capture.size))
        resized = capture.resize((max(1, round(capture.width*scale)), max(1, round(capture.height*scale))), Image.Resampling.LANCZOS)
        powershell = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        script = Path(__file__).with_name("windows_ocr.ps1").read_text(encoding="utf-8-sig")
        with tempfile.TemporaryDirectory(prefix="kakao_ocr_") as temp:
            image_path = Path(temp)/"window.png"
            result_path = Path(temp)/"result.json"
            resized.save(image_path)
            env = dict(os.environ, KAKAO_UI_OCR_IMAGE=str(image_path), KAKAO_UI_OCR_RESULT=str(result_path))
            try:
                process = subprocess.run([str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                                         env=env, capture_output=True, timeout=40,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
            except subprocess.TimeoutExpired:
                raise RuntimeError("Windows OCR이 40초 안에 응답하지 않았습니다. 다시 시도해 주세요.") from None
            if not result_path.exists():
                details = process.stderr.decode("utf-8", errors="replace")[-800:]
                raise RuntimeError("Windows OCR 실행 실패. " + details)
            payload = json.loads(result_path.read_text(encoding="utf-8-sig"))
        if not payload.get("ok"):
            error = payload.get("error", "Unknown OCR error")
            if "KOREAN_OCR_MISSING" in error:
                raise RuntimeError("Windows 한국어 OCR 구성 요소가 없습니다. 설정 → 시간 및 언어 → 한국어 언어 옵션을 확인하세요. " + error)
            raise RuntimeError("Windows OCR 오류: " + error)
        check_identity(expected)
        if tuple(win32gui.GetWindowRect(hwnd)) != tuple(bounds):
            raise RuntimeError("OCR 처리 중 창이 움직였습니다. 움직이지 않은 상태에서 다시 읽어 주세요.")
        rows = ocr_rows(payload, (left, top), capture.size, resized.size)
        self.ocr_image = capture
        self.ocr_elements = {row["id"]: (row, expected, capture.size) for row in rows}
        self.snapshot = {"window": expected, "backend": "ocr", "elements": rows,
                         "language": payload.get("language"), "truncated": False,
                         "read_errors": 0, "note": "화면 이미지에서 추정한 글자·좌표입니다. UIA 정보가 아닙니다."}
        return self.snapshot

    def act_ocr(self, key, action):
        row, expected, old_size = self.ocr_elements[key]
        if action == "invoke":
            raise RuntimeError("OCR 글자는 Invoke를 지원하지 않습니다. 위치 표시 또는 클릭을 사용하세요.")
        window = focus_window(expected)
        bounds = moved_ocr_rect(row["local_rect"], old_size, win32gui.GetWindowRect(expected["hwnd"]))
        if action == "outline":
            l, t, r, b = bounds
            window.draw_outline(colour="red", thickness=2, rect=RECT(l-3, t-3, r+3, b+3))
            return f"OCR로 읽은 ‘{row['name']}’의 위치를 표시했습니다. 글자 인식은 부정확할 수 있습니다."
        point = ((bounds[0]+bounds[2])//2, (bounds[1]+bounds[3])//2)
        if root_handle(win32gui.WindowFromPoint(point)) != expected["hwnd"]:
            raise RuntimeError("글자 위치가 다른 창에 가려져 있습니다.")
        previous = self.ocr_image.crop(tuple(row["local_rect"]))
        current = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
        if previous.size != current.size:
            raise RuntimeError("화면 배율이 바뀌었습니다. OCR을 다시 실행해 주세요.")
        difference = ImageStat.Stat(ImageChops.difference(previous, current))
        if sum(difference.mean)/len(difference.mean) > 8:
            raise RuntimeError("글자 주변 화면이 바뀌었습니다. OCR을 다시 실행한 뒤 선택해 주세요.")
        ensure_foreground(expected)
        self.typed = False
        if action == "double":
            mouse.double_click(coords=point)
        else:
            mouse.click(coords=point)
        return f"OCR 글자 ‘{row['name']}’ 위치에 {action} 요청을 보냈습니다. 결과를 확인하세요."

    def selected(self, key):
        if key not in self.elements:
            raise RuntimeError("UI 정보를 다시 읽고 요소를 선택해 주세요.")
        element, old, expected = self.elements[key]
        check_identity(expected)
        # Never silently retarget a stale element reference.
        if element.process_id() != expected["pid"] or element.window_text() != old["name"]:
            raise RuntimeError("요소가 바뀌었습니다. UI 정보를 다시 읽어 주세요.")
        element.verify_actionable()
        return element, old, expected

    def act(self, key, action):
        if key in self.ocr_elements:
            return self.act_ocr(key, action)
        element, row, expected = self.selected(key)
        focus_window(expected)
        if action == "outline":
            element.draw_outline(colour="red", thickness=3)
            return "선택 요소의 테두리를 빨간색으로 표시했습니다."
        self.typed = False
        if action == "invoke":
            fn = getattr(element, "invoke", None)
            if fn is None:
                raise RuntimeError("이 요소는 Invoke를 지원하지 않습니다. 클릭을 사용해 주세요.")
            fn()
        elif action in ("click", "double"):
            element.click_input(double=(action == "double"))
        return f"{row['name'] or row['class']}에 {action} 요청을 실행했습니다. 결과는 화면에서 확인하세요."

    def bind_room(self, hwnd):
        self.room = identity(hwnd)
        self.input_target = None
        self.typed = False
        return f"나와의 채팅으로 지정: {self.room['title']} (HWND {hwnd}). 입력창을 지정해 주세요."

    def bind_element(self, key):
        if key in self.ocr_elements:
            raise RuntimeError("OCR 글자를 편집창으로 지정할 수는 없습니다. 아래의 입력 위치 지정을 사용하세요.")
        element, row, expected = self.selected(key)
        if not self.room or expected != self.room:
            raise RuntimeError("먼저 이 창을 나와의 채팅으로 지정해 주세요.")
        role, cls = row["type"].lower(), row["class"].lower()
        if role != "edit" and "edit" not in cls:
            raise RuntimeError("편집 요소로 확인되지 않습니다. 실제 입력창에 마우스를 놓고 위치 지정을 사용하세요.")
        self.input_target = ("element", element)
        self.typed = False
        return f"입력창 지정 완료: {row['name'] or row['class']}"

    def bind_point(self):
        if not self.room:
            raise RuntimeError("먼저 나와의 채팅 창을 지정해 주세요.")
        check_identity(self.room)
        x, y = win32api.GetCursorPos()
        hwnd = self.room["hwnd"]
        if root_handle(win32gui.WindowFromPoint((x, y))) != hwnd:
            raise RuntimeError("마우스가 지정한 채팅 창 위에 없습니다. 다시 시도해 주세요.")
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        self.input_target = ("point", (x-l, y-t, r-l, b-t))
        self.typed = False
        return f"입력 위치 지정 완료: 창 기준 ({x-l}, {y-t}). 창 크기와 내부 배치를 유지하세요."

    def focus_input(self):
        if not self.room or not self.input_target:
            raise RuntimeError("나와의 채팅 창과 메시지 입력창을 먼저 지정해 주세요.")
        focus_window(self.room)
        mode, target = self.input_target
        if mode == "element":
            if target.process_id() != self.room["pid"]:
                raise RuntimeError("입력 요소가 바뀌었습니다.")
            target.verify_actionable()
            target.click_input()
        else:
            dx, dy, width, height = target
            l, t, r, b = win32gui.GetWindowRect(self.room["hwnd"])
            if (r-l, b-t) != (width, height):
                raise RuntimeError("창 크기가 바뀌었습니다. 입력 위치를 다시 지정해 주세요.")
            point = (l+dx, t+dy)
            if root_handle(win32gui.WindowFromPoint(point)) != self.room["hwnd"]:
                raise RuntimeError("입력 위치가 다른 창에 가려져 있습니다.")
            mouse.click(coords=point)
        time.sleep(0.15)
        ensure_foreground(self.room)

    def type_hello(self):
        if self.typed:
            raise RuntimeError("이미 입력 요청을 보냈습니다. 화면 확인 후 전송하거나 입력창을 다시 지정하세요.")
        self.focus_input()
        self.typed = True
        keyboard.send_keys("안녕", pause=0.12, vk_packet=True)
        return "‘안녕’ 입력 요청 완료. 화면에서 글자와 수신자가 맞는지 확인한 뒤 전송하세요."

    def send(self):
        if not self.typed:
            raise RuntimeError("먼저 ‘안녕 입력’을 실행하고 화면의 입력 결과를 확인해 주세요.")
        self.focus_input()
        self.typed = False  # Never retry a possibly successful send automatically.
        keyboard.send_keys("{ENTER}")
        return "Enter 전송 요청을 1회 보냈습니다. 실제 말풍선 생성 여부는 카카오톡에서 확인하세요."


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("카카오톡 UI 탐색 v1.2 · 로컬 OCR 글자 인식")
        self.geometry("1120x820")
        self.minsize(940, 720)
        self.jobs, self.results = queue.Queue(), queue.Queue()
        self.busy = False
        self.window_items = []
        self.latest_snapshot = None
        self.backend = tk.StringVar(value="uia")
        self.search_text = tk.StringVar()
        self.exe = tk.StringVar(value=self.find_exe())
        self.self_checked = tk.BooleanVar(value=False)
        self.build_ui()
        threading.Thread(target=self.worker, daemon=True).start()
        self.after(100, self.poll)
        self.after(400, self.refresh)

    @staticmethod
    def find_exe():
        for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            path = Path(os.environ.get(env, "C:/")) / "Kakao/KakaoTalk/KakaoTalk.exe"
            if path.is_file():
                return str(path)
        return ""

    def build_ui(self):
        self.option_add("*Font", "{Malgun Gothic} 10")
        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="카카오톡 화면을 데이터로 읽고, 한 단계씩 실행합니다.", font=("Malgun Gothic", 15, "bold")).pack(anchor="w")
        ttk.Label(outer, text="UIA에 이름이 없으면 글자 읽기(OCR)를 사용하세요. 카카오톡 창을 한 번 캡처하며, 이미지는 외부로 전송하지 않습니다.").pack(anchor="w", pady=(4, 10))
        bar = ttk.Frame(outer); bar.pack(fill="x")
        ttk.Entry(bar, textvariable=self.exe).pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text="파일 찾기", command=self.browse).pack(side="left", padx=4)
        ttk.Button(bar, text="1. 카카오톡 실행", command=self.launch).pack(side="left")
        bar = ttk.Frame(outer); bar.pack(fill="x", pady=8)
        self.windows_combo = ttk.Combobox(bar, state="readonly")
        self.windows_combo.bind("<<ComboboxSelected>>", self.clear_view)
        self.windows_combo.pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text="2. 창 목록 새로고침", command=self.refresh).pack(side="left", padx=4)
        backend_combo = ttk.Combobox(bar, textvariable=self.backend, values=("uia", "win32", "ocr"), state="readonly", width=7)
        backend_combo.pack(side="left")
        backend_combo.bind("<<ComboboxSelected>>", self.clear_view)
        ttk.Button(bar, text="3. UI 정보 읽기", command=self.inspect).pack(side="left", padx=4)
        bar = ttk.Frame(outer); bar.pack(fill="x", pady=(0, 5))
        ttk.Button(bar, text="마우스로 창 선택 (4초)", command=self.pick_window).pack(side="left")
        ttk.Button(bar, text="선택한 창 전체 표시", command=self.outline_window).pack(side="left", padx=5)
        ttk.Label(bar, text="광고가 선택되면 마우스를 채팅 목록이나 상단 제목 부분에 놓고 창을 지정하세요.").pack(side="left")
        self.snapshot_label = tk.StringVar(value="UI 정보 읽기를 누르면 선택한 창의 데이터가 표시됩니다.")
        ttk.Label(outer, textvariable=self.snapshot_label).pack(anchor="w", pady=(0, 4))
        bar = ttk.Frame(outer); bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="글자 읽기 (로컬 OCR)", command=self.read_ocr).pack(side="left")
        ttk.Label(bar, text="찾을 글자:").pack(side="left", padx=(10, 3))
        search = ttk.Entry(bar, textvariable=self.search_text, width=20)
        search.pack(side="left")
        search.bind("<Return>", lambda event: self.find_text())
        ttk.Button(bar, text="검색 / 선택", command=self.find_text).pack(side="left", padx=4)
        frame = ttk.Frame(outer); frame.pack(fill="both", expand=True)
        cols = ("name", "type", "class", "autoid", "rect", "enabled")
        self.tree = ttk.Treeview(frame, columns=cols, show="tree headings", height=12)
        self.tree.heading("#0", text="요소 ID"); self.tree.column("#0", width=105, stretch=False)
        for key, title, width in zip(cols, ("이름 / 텍스트", "종류", "클래스", "Automation ID", "좌표 L,T,R,B", "활성"), (235, 80, 120, 90, 170, 45)):
            self.tree.heading(key, text=title); self.tree.column(key, width=width, stretch=True)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        hscroll = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=scroll.set, xscrollcommand=hscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew"); scroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1); frame.columnconfigure(0, weight=1)
        bar = ttk.Frame(outer); bar.pack(fill="x", pady=7)
        for title, action in (("선택 요소 표시", "outline"), ("클릭", "click"), ("더블클릭", "double"), ("Invoke", "invoke")):
            ttk.Button(bar, text=title, command=lambda a=action: self.act(a)).pack(side="left", padx=(0, 5))
        ttk.Button(bar, text="UI 데이터 JSON 저장", command=self.export).pack(side="right")
        box = ttk.LabelFrame(outer, text="4. 나와의 채팅에서 ‘안녕’ 보내기", padding=9)
        box.pack(fill="x", pady=5)
        ttk.Label(box, text="위의 클릭 기능이나 직접 조작으로 나와의 채팅을 여세요. 창 목록을 새로고침하고 해당 채팅 창을 선택하세요.").pack(anchor="w")
        bar = ttk.Frame(box); bar.pack(fill="x", pady=5)
        ttk.Checkbutton(bar, text="선택한 창이 내 ‘나와의 채팅’임을 확인했습니다", variable=self.self_checked).pack(side="left")
        ttk.Button(bar, text="채팅 창 지정", command=self.bind_room).pack(side="left", padx=8)
        bar = ttk.Frame(box); bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="선택 요소를 입력창으로 지정", command=self.bind_element).pack(side="left")
        ttk.Button(bar, text="입력 위치 지정 (4초 후 마우스 위치)", command=self.capture).pack(side="left", padx=6)
        bar = ttk.Frame(box); bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="5. 안녕 입력 (전송 안 함)", command=lambda: self.submit("type_hello")).pack(side="left")
        ttk.Button(bar, text="6. 입력 확인 후 Enter로 전송", command=lambda: self.submit("send")).pack(side="left", padx=6)
        ttk.Label(box, text="입력창을 비운 상태에서 시험하세요. 전송은 6번 버튼에서만 실행하며, 성공 여부는 말풍선으로 확인합니다.").pack(anchor="w", pady=3)
        self.status = tk.StringVar(value="준비 중")
        ttk.Label(outer, textvariable=self.status, wraplength=1030).pack(anchor="w", pady=5)
        self.log = tk.Text(outer, height=6, state="disabled", wrap="word")
        self.log.pack(fill="x")

    def worker(self):
        comtypes.CoInitialize()
        engine = Engine()
        try:
            while True:
                method, args, callback = self.jobs.get()
                try:
                    result = getattr(engine, method)(*args)
                    self.results.put((True, result, callback))
                except Exception as exc:
                    self.results.put((False, f"{type(exc).__name__}: {exc}", None))
        finally:
            comtypes.CoUninitialize()

    def poll(self):
        try:
            while True:
                ok, result, callback = self.results.get_nowait()
                self.busy = False
                if not ok:
                    self.note(result)
                elif callback:
                    callback(result)
                else:
                    self.note(result)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def note(self, text):
        text = str(text)
        self.status.set(text)
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("%H:%M:%S ") + text + "\n")
        self.log.see("end"); self.log.configure(state="disabled")

    def submit(self, method, *args, callback=None):
        if self.busy:
            self.note("현재 작업이 끝난 후 다시 눌러 주세요."); return
        self.busy = True
        self.status.set("처리 중… UI 조회가 오래 걸리면 잠시 기다려 주세요.")
        self.jobs.put((method, args, callback))

    def hwnd(self):
        index = self.windows_combo.current()
        if index < 0 or index >= len(self.window_items):
            raise ValueError("창 목록에서 카카오톡 또는 채팅 창을 선택해 주세요.")
        return self.window_items[index]["hwnd"]

    def element_key(self):
        selection = self.tree.selection()
        if not selection:
            raise ValueError("UI 목록에서 요소를 선택해 주세요.")
        if len(selection) != 1:
            raise ValueError("같은 글자가 여러 개일 수 있습니다. 목록에서 한 요소만 선택해 주세요.")
        return selection[0]

    def read_ocr(self):
        if self.busy:
            self.note("현재 작업이 끝난 뒤 시도해 주세요."); return
        self.backend.set("ocr")
        self.clear_view()
        self.inspect()

    def find_text(self):
        query = "".join(self.search_text.get().split()).casefold()
        if not query or not self.latest_snapshot:
            self.note("먼저 글자 읽기 또는 UI 정보 읽기를 실행하고 검색할 이름을 입력하세요."); return
        rows = self.latest_snapshot["elements"]
        exact = [r for r in rows if "".join(r["name"].split()).casefold() == query]
        matches = exact or [r for r in rows if query in "".join(r["name"].split()).casefold()]
        if not matches:
            self.note("일치하는 글자가 없습니다. UIA 결과라면 로컬 OCR로 읽어 보세요. OCR은 이름을 잘못 읽을 수도 있습니다."); return
        keys = [r["id"] for r in matches]
        self.tree.selection_set(keys)
        self.tree.see(keys[0])
        self.tree.focus(keys[0])
        self.note(f"{len(keys)}개를 찾았습니다. 하나만 선택해 위치를 표시하세요. 검색만으로 클릭하지는 않습니다.")

    def browse(self):
        path = filedialog.askopenfilename(filetypes=[("KakaoTalk executable", "KakaoTalk.exe")])
        if path: self.exe.set(path)

    def launch(self):
        path = Path(self.exe.get().strip('"'))
        if not path.is_file() or path.name.lower() != "kakaotalk.exe":
            self.note("파일 찾기로 KakaoTalk.exe를 선택해 주세요."); return
        try:
            subprocess.Popen([str(path)], cwd=str(path.parent))
            self.note("카카오톡을 실행했습니다. 로그인한 뒤 창 목록을 새로고침하세요.")
            self.after(2500, self.refresh)
        except OSError as exc:
            self.note(exc)

    def refresh(self):
        previous = safe(self.hwnd, None)
        def done(items):
            self.show_windows(items, previous)
        self.submit("windows", callback=done)

    def clear_view(self, event=None):
        self.latest_snapshot = None
        self.tree.delete(*self.tree.get_children())
        self.self_checked.set(False)
        self.snapshot_label.set("대상이 바뀌었습니다. 3. UI 정보 읽기를 눌러 주세요.")

    def show_windows(self, items, preferred=None):
        self.window_items = items
        self.windows_combo["values"] = [window_label(item) for item in items]
        if items:
            index = next((n for n, item in enumerate(items) if item["hwnd"] == preferred), 0)
            self.windows_combo.current(index)
        else:
            self.windows_combo.set("")
        self.clear_view()
        self.note(f"카카오톡 창 {len(items)}개. 큰 창부터 표시했습니다. 현재 창: {self.windows_combo.get()}")

    def pick_window(self):
        if self.busy:
            self.note("현재 작업이 끝난 후 시도해 주세요."); return
        self.busy = True
        def done(result):
            self.show_windows(result["items"], result["hwnd"])
            self.note("마우스 아래 카카오톡 창을 선택했습니다. UI 정보 읽기를 눌러 주세요.")
        def tick(seconds):
            if seconds:
                self.status.set(f"{seconds}초 후 창 선택: 광고를 제외한 카카오톡 채팅 목록 또는 제목 위에 마우스를 놓으세요.")
                self.after(1000, lambda: tick(seconds-1))
            else:
                self.jobs.put(("pick_window", (), done))
        tick(4)

    def outline_window(self):
        try: hwnd = self.hwnd()
        except ValueError as exc: self.note(exc); return
        self.submit("outline_window", hwnd)

    def inspect(self):
        if self.busy:
            self.note("현재 작업이 끝난 뒤 시도해 주세요."); return
        try:
            hwnd = self.hwnd()
        except ValueError as exc:
            self.note(exc); return
        self.clear_view()
        def done(data):
            if safe(self.hwnd, None) != data["window"]["hwnd"] or self.backend.get() != data["backend"]:
                self.note("조회 도중 창 또는 backend가 바뀌었습니다. UI 정보를 다시 읽어 주세요."); return
            self.latest_snapshot = data
            self.snapshot_label.set(f"조회 결과: {data['window']['title']} | HWND {data['window']['hwnd']} | {data['backend']} | {len(data['elements'])}개 요소")
            self.tree.delete(*self.tree.get_children())
            for row in data["elements"]:
                self.tree.insert(row["parent"], "end", iid=row["id"], text=row["id"], open=True,
                                 values=(row["name"], row["type"], row["class"], row["automation_id"], str(row["rect"]), row["enabled"]))
            hint = ""
            if data["elements"]:
                _, top, _, bottom = data["elements"][0]["rect"]
                if bottom-top < 180:
                    hint = " 작은 창입니다. 광고 영역이면 마우스로 창 선택을 사용하세요."
            if data["backend"] == "ocr":
                self.note(f"로컬 OCR: {len(data['elements'])}개 글자/문장 영역. 이름을 검색한 뒤 위치 표시 → 클릭을 실행하세요. 화면 내용이 바뀌면 다시 읽으세요.")
            else:
                self.note(f"{data['backend']}: {len(data['elements'])}개 요소. 이름이 없다면 글자 읽기(OCR)를 사용하세요.{hint}")
        self.submit("inspect", hwnd, self.backend.get(), callback=done)

    def act(self, action):
        try: key = self.element_key()
        except ValueError as exc: self.note(exc); return
        self.submit("act", key, action)

    def bind_room(self):
        if not self.self_checked.get():
            self.note("실제 채팅 상대가 본인인지 확인하고 체크해 주세요."); return
        try: hwnd = self.hwnd()
        except ValueError as exc: self.note(exc); return
        self.submit("bind_room", hwnd)

    def bind_element(self):
        try: key = self.element_key()
        except ValueError as exc: self.note(exc); return
        self.submit("bind_element", key)

    def capture(self):
        if self.busy: self.note("현재 작업이 끝난 뒤 시도해 주세요."); return
        self.busy = True
        def tick(seconds):
            if seconds:
                self.status.set(f"{seconds}초 후 위치 지정: 나와의 채팅 입력칸 위에 마우스를 놓으세요. 클릭할 필요 없습니다.")
                self.after(1000, lambda: tick(seconds-1))
            else:
                self.jobs.put(("bind_point", (), None))
        tick(4)

    def export(self):
        if not self.latest_snapshot:
            self.note("먼저 UI 정보를 읽어 주세요."); return
        path = filedialog.asksaveasfilename(defaultextension=".json", initialfile="kakao_ui_snapshot.json", filetypes=[("JSON", "*.json")])
        if path:
            try:
                Path(path).write_text(json.dumps(self.latest_snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
                self.note(f"저장했습니다: {path}")
            except OSError as exc:
                self.note(exc)


if __name__ == "__main__":
    App().mainloop()
