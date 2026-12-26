#!/usr/bin/env python3
"""ShotAsk：Windows 截图后，一键让视觉模型提取文字或总结图片。

用法：运行本文件（或托盘里的 ShotAsk），按 Win+Shift+S 截图。
剪贴板里出现新图片后，鼠标附近会弹出一个小菜单。
"""

from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFont, ImageGrab

try:
    import pystray
except ImportError:  # main() 会给出安装提示
    pystray = None


APP_NAME = "ShotAsk"
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"

CLIPBOARD_POLL_MS = 350
RESULT_POLL_MS = 100
MENU_TIMEOUT_MS = 20000
DEFAULT_MAX_IMAGE_SIDE = 2000

_THREAD_ERRORS: list[str] = []


@dataclass(frozen=True)
class Mode:
    label: str
    prompt: str


MODES: dict[str, Mode] = {
    "extract": Mode(
        label="提取文字",
        prompt=(
            "请逐字提取图片中出现的全部文字。尽量保持原有的顺序、段落和列表结构；"
            "不要总结，不要补充图片中没有的内容；看不清的字写成 [无法辨认]。"
        ),
    ),
    "extract_zh": Mode(
        label="提取文字（翻译为中文）",
        prompt=(
            "请先逐字提取图片中出现的全部文字，保持原有的顺序、段落和列表结构；"
            "如果其中有非中文文字，再把这些文字准确、自然地翻译成中文。"
            "输出分两部分：先写“原文：”，再写“中文翻译：”；"
            "如果原文已经是中文，只需输出原文。"
            "不要总结，不要补充图片中没有的内容；看不清的字写成 [无法辨认]。"
        ),
    ),
    "summary": Mode(
        label="总结图片",
        prompt=(
            "请用中文简明总结这张图片的主要内容。只依据图片中可见的信息；"
            "如果图片模糊或信息不足，请明确说明，不要凭空补充。"
        ),
    ),
    "to_dsh": Mode(label="发送到当前对话", prompt=""),
}


class ConfigError(Exception):
    """config.json 缺失或有问题时抛出。"""


class ApiError(Exception):
    """调用视觉模型失败时抛出。"""


@dataclass(frozen=True)
class AppConfig:
    api_base: str
    model: str
    api_key: str
    timeout_seconds: int = 60
    max_image_side: int = DEFAULT_MAX_IMAGE_SIDE


def _positive_int(value: Any, field: str, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{field} 必须是整数。") from exc
    if result <= 0:
        raise ConfigError(f"{field} 必须大于 0。")
    return result


def load_config(path: Path = CONFIG_PATH) -> AppConfig:
    """读取 config.json；环境变量 SHOTASK_* 可以覆盖对应字段。"""
    if not path.exists():
        raise ConfigError(
            "还没有 config.json。\n"
            f"请把 {BASE_DIR / 'config.example.json'} 复制为 config.json，"
            "然后填入你的 API Key。"
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"config.json 不是合法的 JSON：第 {exc.lineno} 行附近有误。"
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigError("config.json 的顶层必须是一个 JSON 对象。")

    api_key = (os.environ.get("SHOTASK_API_KEY") or str(raw.get("api_key") or "")).strip()
    api_base = (os.environ.get("SHOTASK_API_BASE") or str(raw.get("api_base") or "")).strip()
    model = (os.environ.get("SHOTASK_MODEL") or str(raw.get("model") or "")).strip()

    if not api_key or api_key in {"YOUR_API_KEY", "PASTE_YOUR_API_KEY_HERE"}:
        raise ConfigError(
            "config.json 里还没有填 api_key。\n"
            "请填入视觉模型的 API Key（不要把 config.json 提交到 Git）。"
        )
    if not api_base:
        raise ConfigError("config.json 里缺少 api_base。")
    if not model:
        raise ConfigError("config.json 里缺少 model。")

    return AppConfig(
        api_base=api_base,
        model=model,
        api_key=api_key,
        timeout_seconds=_positive_int(raw.get("timeout_seconds"), "timeout_seconds", 60),
        max_image_side=_positive_int(
            raw.get("max_image_side"), "max_image_side", DEFAULT_MAX_IMAGE_SIDE
        ),
    )


def chat_completions_url(api_base: str) -> str:
    base = api_base.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ConfigError("api_base 必须以 http:// 或 https:// 开头。")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def image_to_data_url(image: Image.Image, max_side: int = DEFAULT_MAX_IMAGE_SIDE) -> str:
    """把剪贴板图片缩到合适大小，转成 data URL；原图不会被修改。"""
    working = image
    if working.mode == "P":
        working = working.convert("RGBA")
    if working.mode in {"RGBA", "LA"}:
        background = Image.new("RGB", working.size, "white")
        background.paste(working, mask=working.getchannel("A"))
        working = background
    else:
        working = working.convert("RGB")

    if max(working.size) > max_side:
        ratio = max_side / max(working.size)
        new_size = (
            max(1, round(working.width * ratio)),
            max(1, round(working.height * ratio)),
        )
        working = working.resize(new_size, Image.Resampling.LANCZOS)

    buffer = io.BytesIO()
    working.save(buffer, format="PNG", optimize=True)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return "data:image/png;base64," + encoded


def build_payload(prompt: str, data_url: str, model: str) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "stream": False,
    }


def extract_response_text(data: Any) -> str:
    if not isinstance(data, dict) or not data.get("choices"):
        raise ApiError("API 返回格式不符合预期：找不到 choices。")
    choice = data["choices"][0]
    if not isinstance(choice, dict):
        raise ApiError("API 返回格式不符合预期。")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise ApiError("API 返回格式不符合预期：找不到 message。")
    content = message.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        content = "\n".join(parts)
    if not isinstance(content, str) or not content.strip():
        raise ApiError("模型返回中没有可显示的文本。")
    return content.strip()


def _response_detail(response: requests.Response) -> str:
    text = response.text.strip()
    if len(text) > 500:
        text = text[:500] + "…"
    return text or "(空响应)"


def call_vision_api(image: Image.Image, mode_key: str, config: AppConfig) -> str:
    """把图片发给 OpenAI-compatible 的 vision chat completions 接口。"""
    mode = MODES[mode_key]
    url = chat_completions_url(config.api_base)
    payload = build_payload(
        mode.prompt,
        image_to_data_url(image, config.max_image_side),
        config.model,
    )
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
    }
    try:
        response = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=config.timeout_seconds,
        )
    except requests.exceptions.Timeout as exc:
        raise ApiError(f"请求超时（{config.timeout_seconds} 秒）。请检查网络或稍后再试。") from exc
    except requests.exceptions.RequestException as exc:
        raise ApiError(f"网络请求失败：{exc}") from exc

    if response.status_code >= 400:
        hint = ""
        if response.status_code in (401, 403):
            hint = "API Key 无效、没有权限，或者模型名不对。\n"
        raise ApiError(
            f"API 返回 HTTP {response.status_code}。\n{hint}{_response_detail(response)}"
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise ApiError("API 返回的不是合法 JSON：" + _response_detail(response)) from exc
    return extract_response_text(data)


def _clipboard_sequence() -> int:
    return int(ctypes.windll.user32.GetClipboardSequenceNumber())


def _make_tray_icon(size: int = 64) -> Image.Image:
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((3, 3, size - 3, size - 3), radius=14, fill="#2563eb")

    font: Any = None
    windir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for filename in ("msyhbd.ttc", "msyh.ttc", "arialbd.ttf", "segoeuib.ttf"):
        try:
            font = ImageFont.truetype(str(windir / filename), size // 2)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()
    draw.text((size // 2, size // 2 - 1), "问", font=font, fill="white", anchor="mm")
    return icon


def _install_pystray_permission_workaround() -> None:
    """让 pystray 在不允许 ChangeWindowMessageFilterEx 的环境里也能显示托盘。

    这个调用只影响 Explorer 重启后的托盘恢复消息，不是创建托盘图标所必需。
    某些 Windows 环境会返回 WinError 5，原来的 pystray 会让整个托盘线程退出。
    """
    if pystray is None:
        return
    try:
        from pystray import _win32 as pystray_win32
    except ImportError:
        return
    change_filter = getattr(pystray_win32.win32, "ChangeWindowMessageFilterEx", None)
    if change_filter is None:
        return

    def tolerant_change_filter(*args: Any, **kwargs: Any) -> Any:
        try:
            return change_filter(*args, **kwargs)
        except PermissionError:
            return False

    pystray_win32.win32.ChangeWindowMessageFilterEx = tolerant_change_filter


class ShotAskApp:
    """托盘程序：监听剪贴板、弹菜单、发请求、显示结果。"""

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()

        self.paused = False
        self.busy = False
        self._quit_requested = False
        self._shutdown_done = False
        self._parent_gone = False

        self._tray: Any = None
        self._menu_win: tk.Toplevel | None = None
        self._menu_image: Image.Image | None = None
        self._menu_after_id: str | None = None
        self._translate_var = tk.BooleanVar(master=self.root, value=False)

        self._result_win: tk.Toplevel | None = None
        self._result_heading: tk.Label | None = None
        self._result_text: tk.Text | None = None
        self._result_copy_button: tk.Button | None = None
        self._result_value = ""

        self._messages: queue.Queue[tuple[str, str, str, float]] = queue.Queue()
        self._last_sequence = _clipboard_sequence()

        if os.environ.get("SHOTASK_PARENT_PIPE") == "1" and sys.stdin is not None:
            threading.Thread(target=self._watch_parent_pipe, daemon=True).start()

        self._start_tray()
        self.root.after(CLIPBOARD_POLL_MS, self._poll_clipboard)
        self.root.after(RESULT_POLL_MS, self._poll_messages)
        self.root.after(3000, self._check_tray_ready)

    # ---------------------------------------------------------------- tray

    def _start_tray(self) -> None:
        if pystray is None:
            raise RuntimeError("pystray is not installed")
        _install_pystray_permission_workaround()
        menu = pystray.Menu(
            pystray.MenuItem("打开配置文件夹", self._tray_open_config),
            pystray.MenuItem(self._pause_label, self._tray_toggle_pause),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出 ShotAsk", self._tray_quit),
        )
        self._tray = pystray.Icon(
            "shotask",
            _make_tray_icon(),
            "ShotAsk · 截图后问 AI",
            menu,
        )
        self._tray.run_detached()

    def _pause_label(self, item: Any = None) -> str:
        return "继续监听" if self.paused else "暂停监听"

    def _tray_toggle_pause(self, icon: Any, item: Any) -> None:
        self.paused = not self.paused
        try:
            icon.update_menu()
        except Exception:
            pass

    def _tray_open_config(self, icon: Any, item: Any) -> None:
        target = BASE_DIR
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
        except OSError:
            pass

    def _tray_quit(self, icon: Any, item: Any) -> None:
        self._quit_requested = True

    def _check_tray_ready(self) -> None:
        """托盘若在 3 秒内仍未显示，给出报错并退出，避免无界面地卡住。"""
        if self._shutdown_done or self._quit_requested:
            return
        if self._tray is not None and getattr(self._tray, "visible", False):
            return
        detail = ""
        if _THREAD_ERRORS:
            detail = "\n\n错误：" + _THREAD_ERRORS[-1]
        message = (
            "系统托盘图标没有成功启动。\n\n"
            "请从终端运行 .venv\\Scripts\\python.exe shotask.py 查看具体报错。"
            + detail
        )
        try:
            messagebox.showerror(APP_NAME, message, parent=self.root)
        except Exception:
            pass
        os._exit(1)

    # -------------------------------------------------------- clipboard loop

    def _watch_parent_pipe(self) -> None:
        """由 DSH 插件用 stdin 管道启动时，父进程消失就退出。"""
        try:
            while sys.stdin is not None and sys.stdin.readline():
                pass
        except Exception:
            pass
        self._parent_gone = True

    def _poll_clipboard(self) -> None:
        if self._quit_requested or self._parent_gone:
            self._shutdown()
            return
        try:
            sequence = _clipboard_sequence()
            if sequence != self._last_sequence:
                if self.paused or self.busy:
                    self._last_sequence = sequence
                else:
                    failed = False
                    try:
                        image = ImageGrab.grabclipboard()
                    except Exception:
                        failed = True
                        image = None
                    if not failed:
                        self._last_sequence = sequence
                        if isinstance(image, Image.Image):
                            self._show_menu(image)
        except Exception:
            # 剪贴板可能正被其他程序短暂占用；下一轮再试。
            pass
        self.root.after(CLIPBOARD_POLL_MS, self._poll_clipboard)

    # --------------------------------------------------------------- menu UI

    def _show_menu(self, image: Image.Image) -> None:
        self._close_menu()
        self._menu_image = image

        win = tk.Toplevel(self.root)
        self._menu_win = win
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#cbd5e1")

        card = tk.Frame(win, bg="#ffffff", padx=12, pady=10)
        card.pack(padx=1, pady=1, fill="both", expand=True)

        top = tk.Frame(card, bg="#ffffff")
        top.pack(fill="x")
        tk.Label(
            top, text="ShotAsk", bg="#ffffff", fg="#2563eb",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")
        close = tk.Label(
            top, text="×", bg="#ffffff", fg="#64748b", cursor="hand2",
            font=("Segoe UI", 12),
        )
        close.pack(side="right")
        close.bind("<Button-1>", lambda _event: self._close_menu())
        tk.Label(
            card,
            text=f"已捕获 {image.width}×{image.height} 的截图，要做什么？",
            bg="#ffffff", fg="#0f172a",
            font=("Microsoft YaHei UI", 10),
        ).pack(anchor="w", pady=(4, 8))

        for number, key in enumerate(("extract", "summary", "to_dsh"), start=1):
            button = tk.Button(
                card,
                text=f"{number}   {MODES[key].label}",
                command=lambda key=key: self._start_request(key),
                anchor="w",
                font=("Microsoft YaHei UI", 10),
                bg="#f1f5f9", fg="#0f172a",
                activebackground="#dbeafe", activeforeground="#0f172a",
                relief="flat", bd=0, padx=10, pady=6, cursor="hand2",
            )
            button.pack(fill="x", pady=3)
            if key == "extract":
                translate_check = tk.Checkbutton(
                    card,
                    text="   提取文字时翻译为中文",
                    variable=self._translate_var,
                    anchor="w",
                    font=("Microsoft YaHei UI", 9),
                    bg="#ffffff", fg="#475569",
                    activebackground="#ffffff", activeforeground="#0f172a",
                    selectcolor="#ffffff",
                    highlightthickness=0, bd=0,
                    cursor="hand2",
                )
                translate_check.pack(fill="x", padx=8, pady=(0, 4))

        tk.Label(
            card, text="Esc 关闭 · 约 20 秒后自动收起",
            bg="#ffffff", fg="#94a3b8", font=("Microsoft YaHei UI", 8),
        ).pack(anchor="e", pady=(4, 0))

        win.bind("<Escape>", lambda _event: self._close_menu())
        win.bind("1", lambda _event: self._start_request("extract"))
        win.bind("2", lambda _event: self._start_request("summary"))
        win.bind("3", lambda _event: self._start_request("to_dsh"))
        win.update_idletasks()
        width = max(win.winfo_reqwidth(), 300)
        height = win.winfo_reqheight()
        px, py = self.root.winfo_pointerxy()
        screen_w, screen_h = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(8, min(px - 20, screen_w - width - 8))
        y = max(8, min(py + 24, screen_h - height - 48))
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.deiconify()
        win.lift()
        win.focus_force()
        self._menu_after_id = win.after(MENU_TIMEOUT_MS, self._close_menu)

    def _close_menu(self) -> None:
        if self._menu_after_id is not None:
            try:
                self.root.after_cancel(self._menu_after_id)
            except tk.TclError:
                pass
            self._menu_after_id = None
        if self._menu_win is not None:
            try:
                self._menu_win.destroy()
            except tk.TclError:
                pass
        self._menu_win = None
        self._menu_image = None

    # ------------------------------------------------------------- request

    def _start_request(self, mode_key: str) -> None:
        if mode_key not in MODES or self.busy:
            return
        image = self._menu_image
        self._close_menu()
        if image is None:
            return
        if mode_key == "extract" and self._translate_var.get():
            mode_key = "extract_zh"
        if mode_key == "to_dsh":
            self._start_send_to_dsh(image)
            return
        try:
            config = load_config()
        except ConfigError as exc:
            messagebox.showerror("ShotAsk · 配置还没准备好", str(exc), parent=self.root)
            return

        self.busy = True
        self._open_result_window(mode_key)
        worker = threading.Thread(
            target=self._request_worker,
            args=(mode_key, image, config),
            daemon=True,
        )
        worker.start()

    def _start_send_to_dsh(self, image: Image.Image) -> None:
        origin = os.environ.get("SHOTASK_DSH_ORIGIN", "").strip().rstrip("/")
        if not origin:
            messagebox.showerror(
                "ShotAsk · 发送到当前对话",
                "当前没有连接到 DSH。\n\n"
                "请从 DSH 界面里的「截图问问」开关启动 ShotAsk，再使用这个选项。",
                parent=self.root,
            )
            return
        try:
            max_side = load_config().max_image_side
        except ConfigError:
            max_side = DEFAULT_MAX_IMAGE_SIDE
        self.busy = True
        self._open_result_window("to_dsh")
        threading.Thread(
            target=self._send_to_dsh_worker,
            args=(image, origin, max_side),
            daemon=True,
        ).start()

    def _send_to_dsh_worker(self, image: Image.Image, origin: str, max_side: int) -> None:
        started = time.monotonic()
        try:
            data_url = image_to_data_url(image, max_side)
            response = requests.post(
                origin + "/shotask-api/pending",
                json={"dataUrl": data_url, "name": "shotask-screenshot.png"},
                timeout=30,
            )
            if response.status_code >= 400:
                detail = response.text.strip()[:300]
                raise RuntimeError(f"HTTP {response.status_code}: {detail}")
            payload = response.json()
            if not payload.get("ok"):
                raise RuntimeError(str(payload.get("error") or "DSH 没有接受截图"))
            text = (
                "截图已发送到 DSH 当前对话。\n\n"
                "请切回 DSH，在输入框里输入你的问题，然后按 Enter 发送。"
            )
            self._messages.put(("ok", "to_dsh", text, time.monotonic() - started))
        except Exception as exc:
            self._messages.put(("error", "to_dsh", str(exc), time.monotonic() - started))

    def _request_worker(self, mode_key: str, image: Image.Image, config: AppConfig) -> None:
        started = time.monotonic()
        try:
            text = call_vision_api(image, mode_key, config)
        except Exception as exc:
            self._messages.put(("error", mode_key, str(exc), time.monotonic() - started))
        else:
            self._messages.put(("ok", mode_key, text, time.monotonic() - started))

    def _poll_messages(self) -> None:
        if self._quit_requested or self._parent_gone:
            self._shutdown()
            return
        while True:
            try:
                kind, mode_key, payload, elapsed = self._messages.get_nowait()
            except queue.Empty:
                break
            self._handle_result(kind, mode_key, payload, elapsed)
        self.root.after(RESULT_POLL_MS, self._poll_messages)

    # ---------------------------------------------------------- result window

    def _open_result_window(self, mode_key: str) -> None:
        self._close_result_window()
        win = tk.Toplevel(self.root)
        self._result_win = win
        win.withdraw()
        win.title(f"ShotAsk · {MODES[mode_key].label}")
        win.configure(bg="#ffffff")
        win.minsize(480, 280)

        heading = tk.Label(
            win,
            text=f"ShotAsk · {MODES[mode_key].label} · 处理中…",
            bg="#ffffff", fg="#0f172a", anchor="w",
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        heading.pack(fill="x", padx=16, pady=(14, 6))
        self._result_heading = heading

        body = tk.Frame(win, bg="#ffffff")
        body.pack(fill="both", expand=True, padx=16, pady=6)
        text_box = tk.Text(
            body, wrap="word", bg="#f8fafc", fg="#111827",
            font=("Microsoft YaHei UI", 10), relief="flat",
            padx=12, pady=10, highlightthickness=0,
        )
        scroll = tk.Scrollbar(body, command=text_box.yview)
        text_box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text_box.pack(side="left", fill="both", expand=True)
        loading_text = (
            "正在发送截图到 DSH……"
            if mode_key == "to_dsh"
            else "正在请求视觉模型，请稍候……"
        )
        text_box.insert("1.0", loading_text)
        text_box.configure(state="disabled")
        self._result_text = text_box

        bottom = tk.Frame(win, bg="#ffffff")
        bottom.pack(fill="x", padx=16, pady=(0, 12))
        copy_button = tk.Button(
            bottom, text="复制结果", command=self._copy_result, state="disabled",
            font=("Microsoft YaHei UI", 9), padx=12, pady=4,
        )
        copy_button.pack(side="left")
        tk.Button(
            bottom, text="关闭", command=self._close_result_window,
            font=("Microsoft YaHei UI", 9), padx=12, pady=4,
        ).pack(side="right")
        self._result_copy_button = copy_button

        win.protocol("WM_DELETE_WINDOW", self._close_result_window)
        win.bind("<Escape>", lambda _event: self._close_result_window())
        win.update_idletasks()
        width, height = 640, 440
        screen_w, screen_h = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.attributes("-topmost", True)
        win.deiconify()
        win.lift()
        win.focus_force()

    def _set_result_text(self, text: str) -> None:
        if self._result_text is None:
            return
        try:
            self._result_text.configure(state="normal")
            self._result_text.delete("1.0", "end")
            self._result_text.insert("1.0", text)
            self._result_text.configure(state="disabled")
            self._result_text.see("1.0")
        except tk.TclError:
            pass

    def _handle_result(self, kind: str, mode_key: str, payload: str, elapsed: float) -> None:
        self.busy = False
        try:
            window_exists = self._result_win is not None and bool(self._result_win.winfo_exists())
        except tk.TclError:
            window_exists = False
        if not window_exists:
            self._open_result_window(mode_key)

        if kind == "ok":
            self._result_value = payload
            self._set_result_text(payload)
            if self._result_heading is not None:
                self._result_heading.configure(
                    text=f"ShotAsk · {MODES[mode_key].label} · {elapsed:.1f} 秒"
                )
            if self._result_copy_button is not None:
                self._result_copy_button.configure(state="normal")
        else:
            self._result_value = ""
            if mode_key == "to_dsh":
                error_text = (
                    "发送失败：\n\n"
                    + payload
                    + "\n\n请确认 DSH 正在运行，并且 ShotAsk 是从 DSH 里的「截图问问」开关启动的。"
                )
            else:
                error_text = (
                    "请求失败：\n\n"
                    + payload
                    + "\n\n请检查 config.json 里的 api_base、model、api_key。"
                )
            self._set_result_text(error_text)
            if self._result_heading is not None:
                self._result_heading.configure(
                    text=f"ShotAsk · {MODES[mode_key].label} · "
                    + ("发送失败" if mode_key == "to_dsh" else "请求失败")
                )
            if self._result_copy_button is not None:
                self._result_copy_button.configure(state="disabled")

        if self._result_win is not None:
            try:
                self._result_win.deiconify()
                self._result_win.lift()
                self._result_win.focus_force()
            except tk.TclError:
                pass

    def _copy_result(self) -> None:
        if not self._result_value:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._result_value)
            self.root.update()
        except tk.TclError:
            return
        button = self._result_copy_button
        if button is not None:
            try:
                button.configure(text="已复制")
                self.root.after(1500, lambda: self._reset_copy_button(button))
            except tk.TclError:
                pass

    @staticmethod
    def _reset_copy_button(button: tk.Button) -> None:
        try:
            button.configure(text="复制结果")
        except tk.TclError:
            pass

    def _close_result_window(self) -> None:
        if self._result_win is not None:
            try:
                self._result_win.destroy()
            except tk.TclError:
                pass
        self._result_win = None
        self._result_heading = None
        self._result_text = None
        self._result_copy_button = None
        self._result_value = ""

    # --------------------------------------------------------------- shutdown

    def _shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        try:
            if self._tray is not None:
                self._tray.stop()
        except Exception:
            pass
        try:
            self.root.quit()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


def main() -> int:
    if sys.platform != "win32":
        print("ShotAsk 目前只支持 Windows。", file=sys.stderr)
        return 1

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

    if pystray is None:
        message = (
            "缺少依赖 pystray。\n\n"
            "请在 ShotAsk 项目目录运行：\n"
            r".venv\Scripts\python.exe -m pip install -r requirements.txt"
        )
        try:
            ctypes.windll.user32.MessageBoxW(0, message, APP_NAME, 0x10)
        except Exception:
            print(message, file=sys.stderr)
        return 1

    previous_hook = threading.excepthook

    def capture_thread_error(args: threading.ExceptHookArgs) -> None:
        _THREAD_ERRORS.append(f"{args.exc_type.__name__}: {args.exc_value}")
        previous_hook(args)

    threading.excepthook = capture_thread_error

    app = ShotAskApp()
    try:
        app.root.mainloop()
    except KeyboardInterrupt:
        app._shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
