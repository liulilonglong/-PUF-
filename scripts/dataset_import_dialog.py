"""A small two-step import dialog: inspect all files, then commit the snapshot."""

from __future__ import annotations

import queue
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .labeled_dataset import DatasetValidationError, RULES_TEXT, import_dataset, round_sort_key, scan_dataset


class DatasetImportDialog(tk.Toplevel):
    def __init__(self, master, destination, on_import):
        super().__init__(master)
        self.title("导入图片集")
        self.geometry("820x640")
        self.minsize(720, 560)
        self.transient(master)
        self.grab_set()
        self.destination = Path(destination)
        self.on_import = on_import
        self.messages = queue.Queue()
        self.scan = None
        self.checked_path = None
        self.busy = False
        self.source = tk.StringVar()
        self.status = tk.StringVar(value="先选择只包含本次图片的文件夹，检查通过后再确认导入。")
        self.source.trace_add("write", self.invalidate)
        frame = ttk.Frame(self, padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="把图片整理成有身份标签的数据集", font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
        ttk.Label(frame, text="支持文件名或文件夹标注；发现不合规图片时，整批拒绝导入。",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 12))
        line = ttk.Frame(frame)
        line.pack(fill="x")
        self.entry = ttk.Entry(line, textvariable=self.source)
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.browse_button = ttk.Button(line, text="选择文件夹…", command=self.browse)
        self.browse_button.pack(side="left")
        help_line = ttk.Frame(frame)
        help_line.pack(fill="x", pady=(10, 10))
        ttk.Label(help_line, text="例如 K0001_Camera1_A.png 或 K0001/Camera1/A.png").pack(side="left")
        ttk.Button(help_line, text="查看完整规范", command=self.show_rules).pack(side="right")
        self.summary = ttk.Label(frame, text="尚未检查", wraplength=740)
        self.summary.pack(fill="x", pady=(0, 10))
        preview = ttk.Frame(frame)
        preview.pack(fill="both", expand=True)
        self.table = ttk.Treeview(preview, columns=("id", "camera", "round", "path"), show="headings", height=7)
        for name, caption, width in (("id", "实物身份", 100), ("camera", "相机", 90),
                                     ("round", "轮次", 65), ("path", "原图位置", 440)):
            self.table.heading(name, text=caption)
            self.table.column(name, width=width, minwidth=60)
        scrollbar = ttk.Scrollbar(preview, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        detail_area = ttk.Frame(frame)
        detail_area.pack(fill="both", pady=(10, 8))
        self.details = tk.Text(detail_area, height=6, wrap="word", font=("Microsoft YaHei UI", 9),
                               relief="flat", background="white", state="disabled")
        detail_scroll = ttk.Scrollbar(detail_area, orient="vertical", command=self.details.yview)
        self.details.configure(yscrollcommand=detail_scroll.set)
        self.details.pack(side="left", fill="both", expand=True)
        detail_scroll.pack(side="right", fill="y")
        ttk.Label(frame, textvariable=self.status, wraplength=740, style="Muted.TLabel").pack(fill="x")
        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=(14, 0))
        self.check_button = ttk.Button(actions, text="检查图片", command=self.check)
        self.check_button.pack(side="left")
        self.import_button = ttk.Button(actions, text="确认导入", style="Primary.TButton", state="disabled", command=self.commit)
        self.import_button.pack(side="right")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(100, self.poll)

    def invalidate(self, *_args):
        self.scan = None
        self.checked_path = None
        if hasattr(self, "import_button"):
            self.import_button.configure(state="disabled")
            self.summary.configure(text="目录已变更，请重新检查")
            self.table.delete(*self.table.get_children())
            self.write_details("")

    def browse(self):
        selected = filedialog.askdirectory(parent=self, title="选择本次要导入的图片文件夹")
        if selected:
            self.source.set(selected)
            self.check()

    def show_rules(self):
        window = tk.Toplevel(self)
        window.title("图片标注规范与例子")
        window.geometry("760x490")
        window.transient(self)
        text = tk.Text(window, wrap="word", font=("Microsoft YaHei UI", 11), padx=18, pady=18)
        text.pack(fill="both", expand=True)
        text.insert("1.0", RULES_TEXT)
        text.configure(state="disabled")

    def write_details(self, text):
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", text)
        self.details.configure(state="disabled")

    def set_busy(self, busy):
        self.busy = busy
        for widget in (self.entry, self.browse_button, self.check_button):
            widget.configure(state="disabled" if busy else "normal")
        self.import_button.configure(state="normal" if self.scan is not None and not busy else "disabled")

    def check(self):
        if self.busy:
            return
        source = self.source.get().strip()
        if not source:
            messagebox.showerror("请选择图片目录", "请先选择本次要导入的图片文件夹。", parent=self)
            return
        self.invalidate()
        self.set_busy(True)
        self.status.set("正在逐张核对标注、图片格式和重复记录…")

        def worker():
            try:
                self.messages.put(("scan", scan_dataset(source)))
            except Exception as exc:
                self.messages.put(("error", exc))
        threading.Thread(target=worker, daemon=True).start()

    def commit(self):
        if self.busy or self.scan is None:
            return
        if self.source.get().strip() != self.checked_path:
            self.invalidate()
            return
        scan = self.scan
        self.set_busy(True)
        self.status.set("正在复核并保存；原图不会被修改…")

        def worker():
            try:
                def progress(done, total, label):
                    if done % 25 == 0 or done == total:
                        self.messages.put(("progress", label))
                result = import_dataset(scan, self.destination, progress=progress)
                self.messages.put(("imported", result))
            except Exception as exc:
                self.messages.put(("error", exc))
        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "progress":
                    self.status.set(payload)
                elif kind == "scan":
                    self.scan = payload
                    self.checked_path = self.source.get().strip()
                    self.set_busy(False)
                    rounds = sorted({row["round"] for row in payload.rows}, key=round_sort_key)
                    self.summary.configure(text=f"检查通过：{len(payload.rows)} 张图片 · {len(payload.identities)} 个实物\n"
                                           f"相机：{', '.join(payload.cameras)}；轮次：{', '.join(rounds)}")
                    for row in payload.rows:
                        self.table.insert("", "end", values=(row["material_id"], row["camera"], row["round"], row["source_path"]))
                    self.write_details("\n".join(payload.warnings) or "未发现标注冲突或重复标注。")
                    self.status.set(f"已忽略 {payload.ignored} 个非图片文件。确认后创建独立的数据集副本及 labels.db。")
                elif kind == "error":
                    self.scan = None
                    self.set_busy(False)
                    if isinstance(payload, DatasetValidationError):
                        self.summary.configure(text=f"拒绝导入：发现 {len(payload.issues)} 项问题，请修正后重新检查。")
                        self.write_details("\n".join(f"{issue.path}：{issue.reason}" for issue in payload.issues))
                    else:
                        self.summary.configure(text="本次操作未完成")
                        self.write_details(str(payload))
                    self.status.set("未接收这批图片。已有数据集保持原样。")
                elif kind == "imported":
                    self.set_busy(False)
                    self.on_import(payload)
                    messagebox.showinfo("导入完成", f"已生成 labels.db、CSV 清单和原图副本。\n\n{payload}\n\n"
                                        "主界面已切换到此数据集。选择相机后，点击“开始检测”。", parent=self)
                    self.destroy()
                    return
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def close(self):
        if self.busy:
            self.status.set("正在处理本批图片，请完成后关闭窗口。")
        else:
            self.destroy()
