"""TC-U100 Pro 图像采集界面（Windows / DirectShow）。"""

from __future__ import annotations

import queue
import threading
import time
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk

import cv2
from PIL import Image, ImageTk
from pygrabber.dshow_graph import FilterGraph


OUTPUT_DIR = Path(__file__).resolve().parent.parent / "test"
DEVICE_NAME = "TC-U100 Pro"


def find_camera_index() -> int:
    """DirectShow 设备顺序与 OpenCV CAP_DSHOW 的索引对应。"""
    devices = FilterGraph().get_input_devices()
    for index, name in enumerate(devices):
        if DEVICE_NAME.casefold() in name.casefold():
            return index
    raise RuntimeError(f"未找到 {DEVICE_NAME}。当前视频设备：{', '.join(devices) or '无'}")


def save_frame(frame, output_dir: Path = OUTPUT_DIR) -> Path:
    """保存原始 BGR 帧为无损 PNG；使用独占创建避免覆盖。"""
    ok, encoded = cv2.imencode(".png", frame)
    if not ok:
        raise RuntimeError("PNG 编码失败")
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = datetime.now().strftime("TC-U100_Pro_%Y%m%d_%H%M%S_%f")
    for suffix in range(100):
        name = f"{stem}.png" if suffix == 0 else f"{stem}_{suffix}.png"
        path = output_dir / name
        try:
            with path.open("xb") as file:
                file.write(encoded.tobytes())
            return path
        except FileExistsError:
            continue
    raise RuntimeError("文件名冲突，无法保存图像")


class CameraWorker(threading.Thread):
    def __init__(self, messages: queue.Queue):
        super().__init__(daemon=True)
        self.messages = messages
        self.stop_event = threading.Event()
        self.retry_event = threading.Event()
        self.settings_event = threading.Event()
        self.lock = threading.Lock()
        self.frame = None

    def latest_frame(self):
        with self.lock:
            return None if self.frame is None else self.frame.copy()

    def run(self):
        # pygrabber 使用 COM；采集线程须独立初始化。
        import comtypes

        comtypes.CoInitialize()
        try:
            while not self.stop_event.is_set():
                camera = None
                try:
                    index = find_camera_index()
                    camera = cv2.VideoCapture(index, cv2.CAP_DSHOW)
                    if not camera.isOpened():
                        raise RuntimeError(f"无法打开 {DEVICE_NAME}；请关闭占用它的程序")
                    self.messages.put(("status", f"已连接 {DEVICE_NAME} · 点击“采集并保存”", True))
                    failures = 0
                    dark_state = None
                    while not self.stop_event.is_set() and not self.retry_event.is_set():
                        if self.settings_event.is_set():
                            self.settings_event.clear()
                            if not camera.set(cv2.CAP_PROP_SETTINGS, 1):
                                self.messages.put(("status", "此设备未提供可用的 DirectShow 设置窗口", True))
                        ok, frame = camera.read()
                        if ok and frame is not None and frame.size:
                            with self.lock:
                                self.frame = frame
                            failures = 0
                            is_dark = float(frame.mean()) < 2.0
                            if is_dark != dark_state:
                                message = ("画面几乎全黑，请检查视频输入通道和 PAL/NTSC 制式；可点“设备设置”"
                                           if is_dark else f"已连接 {DEVICE_NAME} · 点击“采集并保存”")
                                self.messages.put(("status", message, True))
                                dark_state = is_dark
                        else:
                            failures += 1
                            if failures >= 5:
                                raise RuntimeError("视频流中断，请检查采集盒和视频输入")
                            time.sleep(0.1)
                except Exception as exc:
                    with self.lock:
                        self.frame = None
                    self.messages.put(("status", str(exc), False))
                    self.retry_event.wait(2)
                finally:
                    if camera is not None:
                        camera.release()
                    self.retry_event.clear()
        finally:
            comtypes.CoUninitialize()


class CaptureApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("TC-U100 Pro 图像采集")
        self.root.geometry("820x680")
        self.root.minsize(640, 550)
        self.messages: queue.Queue = queue.Queue()
        self.worker = CameraWorker(self.messages)
        self.photo = None

        main = ttk.Frame(root, padding=18)
        main.pack(fill="both", expand=True)
        ttk.Label(main, text="TC-U100 Pro 图像采集", font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        ttk.Label(main, text=f"保存位置：{OUTPUT_DIR}").pack(anchor="w", pady=(5, 12))

        self.preview = ttk.Label(main, text="正在连接视频设备…", anchor="center", relief="sunken")
        self.preview.pack(fill="both", expand=True)

        row = ttk.Frame(main)
        row.pack(fill="x", pady=(14, 4))
        self.capture_button = ttk.Button(row, text="采集并保存", command=self.capture, state="disabled")
        self.capture_button.pack(side="left")
        ttk.Button(row, text="重新连接", command=self.reconnect).pack(side="left", padx=10)
        ttk.Button(row, text="设备设置…", command=self.open_settings).pack(side="left")
        ttk.Button(row, text="打开保存文件夹", command=self.open_folder).pack(side="left")

        self.status = tk.StringVar(value="正在查找 TC-U100 Pro…")
        ttk.Label(main, textvariable=self.status, wraplength=760).pack(anchor="w", pady=(8, 0))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.worker.start()
        self.root.after(100, self.update_ui)

    def update_ui(self):
        while True:
            try:
                kind, message, connected = self.messages.get_nowait()
            except queue.Empty:
                break
            if kind == "status":
                self.status.set(message)
                if not connected:
                    self.capture_button.configure(state="disabled")

        frame = self.worker.latest_frame()
        if frame is not None:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = Image.fromarray(rgb)
            width = max(1, self.preview.winfo_width() - 12)
            height = max(1, self.preview.winfo_height() - 12)
            image.thumbnail((width, height), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(image)
            self.preview.configure(image=self.photo, text="")
            self.capture_button.configure(state="normal")
        else:
            self.photo = None
            self.preview.configure(image="", text="等待视频画面…")
            self.capture_button.configure(state="disabled")
        self.root.after(100, self.update_ui)

    def capture(self):
        frame = self.worker.latest_frame()
        if frame is None:
            self.status.set("尚未收到视频画面，请稍后重试")
            return
        try:
            path = save_frame(frame)
        except Exception as exc:
            self.status.set(f"保存失败：{exc}")
        else:
            note = "；画面几乎全黑，请检查视频输入" if float(frame.mean()) < 2.0 else ""
            self.status.set(f"已保存：{path}（{frame.shape[1]}×{frame.shape[0]}）{note}")

    def reconnect(self):
        self.status.set("正在重新连接…")
        self.worker.retry_event.set()

    def open_settings(self):
        self.status.set("正在打开采集盒的 DirectShow 设置…")
        self.worker.settings_event.set()

    def open_folder(self):
        import os

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(OUTPUT_DIR)

    def close(self):
        self.worker.stop_event.set()
        self.worker.retry_event.set()
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    CaptureApp(window)
    window.mainloop()
