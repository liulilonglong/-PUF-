"""光学 PUF 质量检测桌面软件。"""

from __future__ import annotations

import os
import csv
import json
import queue
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from scripts.extract_famos import run as run_famos, sample_preview, sample_preview_tiles
from scripts.dataset_import_dialog import DatasetImportDialog
from scripts.extract_labeled import preview_image as labeled_preview, run as run_labeled
from scripts.labeled_dataset import camera_sort_key, load_dataset
from scripts.standardized_data import kind as standardized_kind, run_standardized
from scripts.general_panel import GeneralPanel
from scripts.extract_mim_v1 import run
from scripts.famos_data import ROUNDS
from scripts.quality_metrics import metric_rows
from scripts.zenodo_sources import FIBER_EXTRACTION_GROUP, FIBER_EXTRACTION_PREVIEW, hyper_preview, run_fiber, run_hyper


ROOT = Path(__file__).resolve().parent
DEFAULT_DATA = ROOT / 'data' / ('mim_data2758_standardized' if (ROOT / 'data/mim_data2758_standardized').is_dir() else 'mim_data2758')
MIM_SOURCE = "MIM 数据集"
FAMOS_SOURCE = "FAMOS 全部相机"
FAMOS_CAMERA2 = "FAMOS Camera 2"
FAMOS_CROSS = "FAMOS Camera 1 → 2"
FAMOS_MODES = {
    FAMOS_SOURCE: ("Camera1", "Camera1"),
    FAMOS_CAMERA2: ("Camera2", "Camera2"),
    FAMOS_CROSS: ("Camera1", "Camera2"),
}
HYPER_SOURCE = "Zenodo Hyper"
FIBER_SOURCE = "Zenodo Fiber"
LABELED_SOURCE = "自定义图片集"
IMPORT_ROOT = ROOT / "data" / "imported_datasets"
DATA_PATHS = {
    MIM_SOURCE: DEFAULT_DATA,
    **dict.fromkeys(FAMOS_MODES, ROOT / "data" / "famos"),
    HYPER_SOURCE: ROOT / 'data' / ('zenodo_hyper_standardized' if (ROOT / 'data/zenodo_hyper_standardized').is_dir() else 'zenodo_hyper'),
    FIBER_SOURCE: ROOT / 'data' / ('zenodo_fiber_standardized' if (ROOT / 'data/zenodo_fiber_standardized').is_dir() else 'zenodo_fiber'),
    LABELED_SOURCE: IMPORT_ROOT,
}
SOURCE_NOTES = {
    MIM_SOURCE: "条件 1 和 3 为基线",
    FAMOS_SOURCE: "同样本 A/B/C 三轮采集",
    FAMOS_CAMERA2: "Camera 2 同相机三轮采集",
    FAMOS_CROSS: "Camera 1 A 轮参考，Camera 2 B/C 轮探测",
    HYPER_SOURCE: "10 个级别 × 100 个探测挑战",
    FIBER_SOURCE: "作者发布的光谱签名与浓度分组",
    LABELED_SOURCE: "先导入图片集，再选择相机进行检测",
}
SAMPLE_LABELS = {MIM_SOURCE: "器件", **dict.fromkeys(FAMOS_MODES, "样本"), HYPER_SOURCE: "响应", FIBER_SOURCE: "分组",
                 LABELED_SOURCE: "实物"}
MIM_CONDITIONS = ("条件 1 · 明场基准", "条件 3 · 相机噪声测试", "查看两组图像差异")
FINGERPRINT_PREVIEW_SOURCES = {
    "mim": ("device", "condition", ("C1", "C2", "C3")),
    "famos": ("sample_id", "acquisition", ("K0001", "K0002", "K0003")),
    "zenodo_hyper": ("response_id", None, ("L01-C001",)),
    "zenodo_fiber": ("source", "measurement", (FIBER_EXTRACTION_GROUP,)),
}
FINGERPRINT_PREVIEW_COLUMNS = 16
MIM_CAPTIONS = ("同器件：基准/噪声图", "不同器件 · 条件 1", "不同器件 · 条件 3")
FAMOS_CAPTIONS = ("留出集 Intra-HD", "留出集 Inter-HD", "匹配阈值")
CROSS_CAPTIONS = ("跨相机同样本 HD", "跨相机错样本 HD", "跨相机阈值")
BG = "#f6f8fb"
WHITE = "#ffffff"
TEXT = "#17233b"
MUTED = "#607086"
BLUE = "#225dc7"
BORDER = "#dbe2ec"


class PufApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("光学 PUF 质量检测系统")
        self.geometry("1100x780")
        self.minsize(940, 680)
        self.configure(bg=BG)
        self.messages = queue.Queue()
        self.running = False
        self.result_dir = None
        self.result_source = None
        self.result_kind = None
        self.comparison_info = {}
        self.preview_bitstreams = {}
        self.quality = None
        self.protocol_path = None
        self.plot_image = None
        self.preview_image = None
        self.fiber_extraction_visible = False
        self.data_path = tk.StringVar(value='')
        self.dataset = tk.StringVar(value='')
        self.import_camera = tk.StringVar(value="")
        self.last_imported_path = None
        self.status = tk.StringVar(value="选择数据目录后，点击“开始检测”。")
        self.sample = tk.StringVar(value="C1")
        self.condition = tk.StringVar(value="条件 1 · 明场基准")
        self.quality_view = tk.StringVar(value="质量指标")
        self.protocol_label = tk.StringVar(value="重复采集评价文件（可选）")
        self.configure_style()
        self.build_ui()
        self.status.set('请先导入源数据，提取256位指纹后再入库。首次使用不预置任何指纹。')
        self.data_path.trace_add('write', lambda *_: self.general.reset() if not self.running else None)
        self.after(100, self.poll)

    def configure_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("White.TFrame", background=WHITE)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Microsoft YaHei UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Microsoft YaHei UI", 10))
        style.configure("White.TLabel", background=WHITE, foreground=TEXT, font=("Microsoft YaHei UI", 10))
        style.configure("Metric.TLabel", background=WHITE, foreground=TEXT, font=("Microsoft YaHei UI", 19, "bold"))
        style.configure("MetricCaption.TLabel", background=WHITE, foreground=MUTED, font=("Microsoft YaHei UI", 9))
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 10, "bold"), padding=(18, 9),
                        background=BLUE, foreground=WHITE, borderwidth=0)
        style.map("Primary.TButton", background=[("active", "#174da9"), ("disabled", "#aab8ce")])
        style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=(12, 8),
                        background=WHITE, foreground=TEXT, bordercolor=BORDER)
        style.map("TButton", background=[("active", "#edf3ff")])
        style.configure("TEntry", padding=7, fieldbackground=WHITE, bordercolor=BORDER)
        style.configure("TCombobox", padding=5, fieldbackground=WHITE)
        style.configure("Horizontal.TProgressbar", troughcolor="#e9eef6", background=BLUE, bordercolor="#e9eef6")
        style.configure("TNotebook", background=WHITE, borderwidth=0)
        style.configure("TNotebook.Tab", font=("Microsoft YaHei UI", 10), padding=(16, 9),
                        background="#ecf0f6", foreground=MUTED)
        style.map("TNotebook.Tab", background=[("selected", WHITE)], foreground=[("selected", BLUE)])

    def build_ui(self):
        outer = ttk.Frame(self, padding=(20, 12))
        outer.pack(fill="both", expand=True)

        tk.Label(outer, text="光学 PUF 质量检测", bg=BG, fg=TEXT,
                 font=("Microsoft YaHei UI", 20, "bold")).pack(anchor="w", pady=(0, 12))

        source = ttk.Frame(outer, style="White.TFrame", padding=12)
        source.pack(fill="x")
        source.columnconfigure(0, weight=1)
        choices = ttk.Frame(source, style="White.TFrame")
        choices.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 9))
        ttk.Label(choices, text="数据源", style="White.TLabel").pack(side="left", padx=(0, 8))
        self.source_choice = ttk.Combobox(choices, textvariable=self.dataset,
                                          values=[key for key in DATA_PATHS if key not in (FAMOS_CAMERA2, FAMOS_CROSS)],
                                          width=18, state="readonly")
        self.source_choice.pack(side="left", padx=(0, 12))
        self.source_choice.bind("<<ComboboxSelected>>", self.change_source)
        self.source_note = ttk.Label(choices, text="请选择数据源并导入数据", style="White.TLabel")
        self.source_note.pack(side="left")
        self.camera_controls = ttk.Frame(choices, style="White.TFrame")
        ttk.Label(self.camera_controls, text="相机", style="White.TLabel").pack(side="left", padx=(0, 6))
        self.camera_choice = ttk.Combobox(self.camera_controls, textvariable=self.import_camera,
                                          width=10, state="readonly")
        self.camera_choice.pack(side="left")
        self.import_button = ttk.Button(choices, text="导入图片集…", command=self.open_import)
        self.import_button.pack(side="right", padx=(12, 0))
        self.clear_button = ttk.Button(choices, text='清空当前数据', command=self.clear_current_data)
        self.clear_button.pack(side='right', padx=(12, 0))
        self.entry = ttk.Entry(source, textvariable=self.data_path)
        self.entry.grid(row=1, column=0, sticky="ew", padx=(0, 10))
        self.entry.bind("<FocusOut>", lambda _event: self.refresh_import_cameras())
        self.browse_button = ttk.Button(source, text="导入数据…", command=self.browse)
        self.browse_button.grid(row=1, column=1, padx=(0, 10))
        self.run_button = ttk.Button(source, text="1 提取并入库", style="Primary.TButton", command=self.start)
        self.run_button.grid(row=1, column=2)

        line = ttk.Frame(outer)
        line.pack(fill="x", pady=(10, 12))
        ttk.Label(line, textvariable=self.status, style="Muted.TLabel").pack(side="left")
        self.progress = ttk.Progressbar(line, length=200, maximum=18)
        self.progress.pack(side="right")

        ttk.Style(self).layout('Main.TNotebook.Tab', [])
        self.book = ttk.Notebook(outer, style='Main.TNotebook')
        self.book.pack(fill="both", expand=True)
        self.overview = ttk.Frame(self.book, style="White.TFrame", padding=16)
        self.samples = ttk.Frame(self.book, style="White.TFrame", padding=18)
        self.evaluation = ttk.Frame(self.book, style="White.TFrame", padding=18)
        self.book.add(self.overview, text="检测概览")
        self.book.add(self.samples, text="样本核查")
        self.book.add(self.evaluation, text="指标与场景")
        self.build_overview()
        self.build_samples()
        self.build_evaluation()
        self.general = GeneralPanel(self.book, self, ROOT)
        self.book.insert(0, self.general, text='通用标签分析')
        for frame in (self.overview, self.samples, self.evaluation):
            self.book.hide(frame)
        self.book.select(self.general)

    def build_overview(self):
        self.overview.columnconfigure((0, 1, 2), weight=1)
        self.metric_captions = [tk.StringVar(value=name) for name in MIM_CAPTIONS]
        self.metric_vars = [tk.StringVar(value="—") for _ in MIM_CAPTIONS]
        for col, (caption, variable) in enumerate(zip(self.metric_captions, self.metric_vars)):
            box = ttk.Frame(self.overview, style="White.TFrame")
            box.grid(row=0, column=col, sticky="w", padx=(0, 22), pady=(2, 8))
            ttk.Label(box, textvariable=caption, style="MetricCaption.TLabel").pack(anchor="w")
            ttk.Label(box, textvariable=variable, style="Metric.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Separator(self.overview).grid(row=1, column=0, columnspan=3, sticky="ew", pady=(8, 14))
        self.plot_label = ttk.Label(self.overview, text="运行检测后，这里显示汉明距离分布。", style="White.TLabel")
        self.plot_label.grid(row=2, column=0, columnspan=3, sticky="nsew")
        self.overview.rowconfigure(2, weight=1)
        self.explain = ttk.Label(self.overview,
            text="条件 1 是明场参考图；条件 3 用于考察相机噪声。距离越小，指纹越相似。两组配对不等于完整的同条件重复采集评价，也不作合格判定。",
            style="White.TLabel", wraplength=880)
        self.explain.grid(row=3, column=0, columnspan=3, sticky="w", pady=(12, 10))
        actions = ttk.Frame(self.overview, style="White.TFrame")
        actions.grid(row=4, column=0, columnspan=3, sticky="w")
        self.folder_button = ttk.Button(actions, text="打开结果文件夹", command=self.open_folder, state="disabled")
        self.folder_button.pack(side="left", padx=(0, 10))
        self.report_button = ttk.Button(actions, text="查看检测报告", command=self.open_report, state="disabled")
        self.report_button.pack(side="left")
        self.metadata_button = ttk.Button(actions, text="查看数据说明", command=self.open_metadata)

    def build_samples(self):
        controls = ttk.Frame(self.samples, style="White.TFrame")
        controls.pack(anchor="w", pady=(0, 12))
        self.device_label = ttk.Label(controls, text="器件", style="White.TLabel")
        self.device_label.pack(side="left", padx=(0, 8))
        self.device_choice = ttk.Combobox(controls, textvariable=self.sample,
                                          values=[f"C{i}" for i in range(1, 10)], width=7, state="readonly")
        self.device_choice.pack(side="left", padx=(0, 18))
        self.condition_label = ttk.Label(controls, text="采集条件", style="White.TLabel")
        self.condition_label.pack(side="left", padx=(0, 8))
        self.condition_choice = ttk.Combobox(controls, textvariable=self.condition,
                                             values=MIM_CONDITIONS,
                                             width=18, state="readonly")
        self.condition_choice.pack(side="left")
        self.fiber_extraction_button = ttk.Button(controls, text="查看 Trace 1 指纹提取",
                                                 command=self.toggle_fiber_extraction)
        self.device_choice.bind("<<ComboboxSelected>>", lambda _event: self.update_preview())
        self.device_choice.bind("<Return>", lambda _event: self.update_preview())
        self.condition_choice.bind("<<ComboboxSelected>>", lambda _event: self.update_preview())
        self.sample_info = ttk.Label(self.samples, text="", style="White.TLabel", wraplength=920)
        self.sample_info.pack(anchor="w", pady=(0, 10))
        self.sample_panels = ttk.Frame(self.samples, style="White.TFrame")
        self.sample_panels.pack(anchor="w", fill="x")
        self.preview_label = ttk.Label(self.sample_panels, text="运行检测后，可在这里核对原图、裁剪区域与黑斑掩膜。",
                                       style="White.TLabel")
        self.preview_label.pack(side="left", anchor="nw")

        self.fingerprint_panel = ttk.Frame(self.sample_panels, style="White.TFrame")
        ttk.Label(self.fingerprint_panel, text="256 位数字指纹",
                  style="White.TLabel").pack(anchor="w", pady=(0, 4))
        self.fingerprint_cell = 11
        grid_side = FINGERPRINT_PREVIEW_COLUMNS * self.fingerprint_cell
        self.fingerprint_canvas = tk.Canvas(self.fingerprint_panel, width=grid_side, height=grid_side,
                                            background=WHITE, highlightthickness=0)
        self.fingerprint_canvas.pack(anchor="w")
        self.build_famos_fingerprint_panel()

    def build_famos_fingerprint_panel(self):
        self.famos_fingerprint_panel = ttk.Frame(self.sample_panels, style="White.TFrame")
        self.famos_fingerprint_cell = 8
        grid_side = FINGERPRINT_PREVIEW_COLUMNS * self.famos_fingerprint_cell
        self.famos_preview_widgets = {}
        for column, name in enumerate(ROUNDS):
            pair = ttk.Frame(self.famos_fingerprint_panel, style="White.TFrame")
            pair.grid(row=0, column=column, sticky="nw", padx=(0, 12) if column < len(ROUNDS) - 1 else 0)
            caption = ttk.Label(pair, style="White.TLabel")
            caption.grid(row=0, column=0, sticky="w", pady=(0, 4))
            ttk.Label(pair, text="256 位指纹", style="White.TLabel").grid(
                row=0, column=1, sticky="w", padx=(6, 0), pady=(0, 4))
            photo = ttk.Label(pair, style="White.TLabel", padding=0)
            photo.grid(row=1, column=0, sticky="nw")
            canvas = tk.Canvas(pair, width=grid_side, height=grid_side,
                               background=WHITE, highlightthickness=0)
            canvas.grid(row=1, column=1, sticky="nw", padx=(6, 0))
            self.famos_preview_widgets[name] = (caption, photo, canvas)

    @staticmethod
    def draw_fingerprint(canvas, bitstream: str, cell: int, *, highlight_first: int = 0):
        canvas.delete("all")
        for index, bit in enumerate(bitstream):
            row, column = divmod(index, FINGERPRINT_PREVIEW_COLUMNS)
            x, y = column * cell, row * cell
            is_one = bit == "1"
            canvas.create_rectangle(x, y, x + cell, y + cell,
                                    fill=BLUE if is_one else WHITE, outline=BORDER)
            canvas.create_text(x + cell / 2, y + cell / 2, text=bit,
                               fill=WHITE if is_one else TEXT, font=("Consolas", -(cell - 1)))
        if highlight_first:
            canvas.create_rectangle(1, 1, highlight_first * cell, cell,
                                    outline="#c06316", width=2, tags="highlight")

    def show_famos_fingerprints(self, tiles, bitstreams):
        self.preview_label.pack_forget()
        for name, camera, image in tiles:
            caption, photo, canvas = self.famos_preview_widgets[name]
            caption.configure(text=f"{camera} / {name}")
            photo.image = ImageTk.PhotoImage(image)
            photo.configure(image=photo.image)
            self.draw_fingerprint(canvas, bitstreams[name], self.famos_fingerprint_cell)
        self.famos_fingerprint_panel.pack(side="left", anchor="nw")

    def show_fingerprint(self, bitstream: str, *, highlight_first: int = 0):
        self.draw_fingerprint(self.fingerprint_canvas, bitstream, self.fingerprint_cell,
                              highlight_first=highlight_first)
        self.fingerprint_panel.pack(side="left", anchor="nw", padx=(12, 0))

    def toggle_fiber_extraction(self):
        self.update_preview(fiber_extraction=not self.fiber_extraction_visible)

    def browse(self):
        selected = filedialog.askdirectory(title="选择数据目录", initialdir=self.data_path.get() or str(ROOT))
        if selected:
            self.data_path.set(selected)
            self.detect_standardized()
            self.refresh_import_cameras()
            self.status.set('已选择源数据。请按需设置提取参数，再点“1 提取并入库”；尚未写入指纹库。')

    def detect_standardized(self):
        try:
            detected = standardized_kind(Path(self.data_path.get().strip()))
        except (ValueError, OSError):
            return
        if detected:
            selected = self.data_path.get()
            source = {'mim': MIM_SOURCE, 'zenodo_hyper': HYPER_SOURCE, 'zenodo_fiber': FIBER_SOURCE}[detected]
            if self.dataset.get() != source:
                self.dataset.set(source)
                self.change_source()
                self.data_path.set(selected)
            self.source_note.configure(text='规范化标签：先提取，后选择统计方案')
            self.status.set('已识别规范化目录，点击“1 提取并入库”。此阶段不计算指标。')

    def show_fingerprint_source(self,dataset_kind,source_path):
        """Display a stored dataset without requiring its source directory to still exist."""
        self.data_path.set(source_path)
        self.dataset.set({'mim':MIM_SOURCE,'famos':FAMOS_SOURCE,'zenodo_hyper':HYPER_SOURCE,
                          'zenodo_fiber':FIBER_SOURCE,'custom':LABELED_SOURCE}.get(dataset_kind,''))
        self.camera_controls.pack_forget()
        self.source_note.configure(text='已从指纹库加载；可直接选择标签统计')
        self.book.select(self.general)

    def clear_current_data(self):
        """Reset input selection and in-memory display; leave every disk file untouched."""
        if self.running:
            self.status.set('正在处理数据，请完成后再清空当前展示。')
            return
        self.general.reset()
        self.general.reset_store_selection()
        self.dataset.set('')
        self.data_path.set('')
        self.last_imported_path = None
        self.import_camera.set('')
        self.camera_choice.configure(values=[])
        self.camera_controls.pack_forget()
        self.source_note.configure(text='请选择数据源，或浏览数据目录')
        self.result_dir = self.result_source = self.result_kind = None
        self.comparison_info.clear()
        self.preview_bitstreams.clear()
        self.quality = None
        self.protocol_path = None
        self.protocol_label.set('重复采集评价文件（可选）')
        self.plot_image = self.preview_image = None
        self.fiber_extraction_visible = False
        self.sample.set('')
        self.condition.set('')
        for value in self.metric_vars:
            value.set('—')
        self.plot_label.configure(image='', text='尚未计算指标。')
        self.preview_label.configure(image='', text='尚未提取特征。')
        self.sample_info.configure(text='')
        self.fingerprint_canvas.delete('all')
        for caption, photo, canvas in self.famos_preview_widgets.values():
            photo.configure(image='');photo.image=None;canvas.delete('all')
        self.fingerprint_panel.pack_forget()
        self.famos_fingerprint_panel.pack_forget()
        self.fiber_extraction_button.pack_forget()
        self.folder_button.configure(state='disabled')
        self.report_button.configure(state='disabled')
        self.metadata_button.pack_forget()
        self.update_quality_view()
        self.progress.configure(value=0, maximum=18)
        self.book.select(self.general)
        for frame in (self.overview, self.samples, self.evaluation):
            self.book.hide(frame)
        self.status.set('已清空数据源选择、目录和分析展示。请重新选择数据；磁盘文件均保留。')

    def open_import(self):
        if not self.running:
            DatasetImportDialog(self, IMPORT_ROOT, self.import_finished)

    def import_finished(self, path):
        self.last_imported_path = Path(path)
        self.dataset.set(LABELED_SOURCE)
        self.change_source()
        self.status.set('图片集已导入。先提取全部记录，再按相机等标签过滤。')

    def refresh_import_cameras(self):
        if self.dataset.get() != LABELED_SOURCE or self.running:
            return
        try:
            rows = load_dataset(Path(self.data_path.get().strip()))
            cameras = sorted({row["camera"] for row in rows}, key=camera_sort_key)
        except (ValueError, OSError, sqlite3.Error):
            # A directory may still be being typed; show a prompt at Start instead of interrupting.
            cameras = []
        self.camera_choice.configure(values=cameras)
        if self.import_camera.get() not in cameras:
            self.import_camera.set(cameras[0] if cameras else "")

    def change_source(self, _event=None):
        source = self.dataset.get()
        is_mim = source == MIM_SOURCE
        self.data_path.set(str(self.last_imported_path) if source == LABELED_SOURCE and self.last_imported_path else '')
        self.source_note.configure(text='请导入要处理的源数据；不会自动扫描内置数据目录')
        self.camera_controls.pack_forget()
        self.source_note.pack(side='left')
        self.protocol_text.configure(textvariable=self.protocol_label if is_mim else "",
                                     text="" if is_mim else "使用该数据源的内置评价协议")
        for button in self.protocol_buttons:
            button.configure(state="normal" if is_mim else "disabled")
        self.result_dir = None
        self.quality = None
        self.update_quality_view()
        self.comparison_info = {}
        self.preview_bitstreams.clear()
        self.status.set('请点“导入数据…”选择目录，再点“1 提取并入库”。')
        self.progress.configure(value=0)
        captions = {MIM_SOURCE: MIM_CAPTIONS, FAMOS_SOURCE: FAMOS_CAPTIONS,
                    FAMOS_CAMERA2: FAMOS_CAPTIONS, FAMOS_CROSS: CROSS_CAPTIONS,
                    LABELED_SOURCE: FAMOS_CAPTIONS}.get(source, ("", "", ""))
        for caption, name in zip(self.metric_captions, captions):
            caption.set(name)
        for variable in self.metric_vars:
            variable.set("—")
        self.plot_label.configure(image="", text="运行检测后，这里显示比较结果分布。")
        self.folder_button.configure(state="disabled")
        self.report_button.configure(state="disabled")
        self.metadata_button.pack_forget()
        self.explain.configure(text=SOURCE_NOTES[source])
        self.preview_label.configure(image="", text="运行检测后，可在这里核查样本或分组。")
        self.preview_label.pack(side="left", anchor="nw")
        self.fingerprint_panel.pack_forget()
        self.famos_fingerprint_panel.pack_forget()
        self.fiber_extraction_button.pack_forget()
        self.fiber_extraction_visible = False
        self.sample_info.configure(text="")
        self.device_choice.configure(values=[], state="disabled")
        self.sample.set("")
        self.device_label.configure(text=SAMPLE_LABELS[source])
        self.condition_choice.configure(state="disabled")

    def build_evaluation(self):
        controls = ttk.Frame(self.evaluation, style="White.TFrame")
        controls.pack(fill="x", pady=(0, 12))
        selector = ttk.Combobox(controls, textvariable=self.quality_view,
                                values=("质量指标", "扰动评价", "场景评析", "论文分组对照", "数据标签与说明"),
                                width=16, state="readonly")
        selector.pack(side="left", padx=(0, 14))
        selector.bind("<<ComboboxSelected>>", lambda _event: self.update_quality_view())
        self.protocol_text = ttk.Label(controls, textvariable=self.protocol_label, style="White.TLabel")
        self.protocol_text.pack(side="left")
        clear = ttk.Button(controls, text="清除", command=self.clear_protocol)
        clear.pack(side="right")
        browse = ttk.Button(controls, text="选择评价文件…", command=self.browse_protocol)
        browse.pack(side="right", padx=(8, 8))
        self.protocol_buttons = (clear, browse)

        area = ttk.Frame(self.evaluation, style="White.TFrame")
        area.pack(fill="both", expand=True)
        self.quality_table = ttk.Treeview(area, columns=("name", "value"), show="headings", selectmode="browse")
        self.quality_table.heading("name", text="项目")
        self.quality_table.heading("value", text="结果")
        self.quality_table.column("name", width=380, minwidth=220)
        self.quality_table.column("value", width=420, minwidth=220)
        scrollbar = ttk.Scrollbar(area, orient="vertical", command=self.quality_table.yview)
        self.quality_table.configure(yscrollcommand=scrollbar.set)
        self.quality_table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.quality_detail = ttk.Label(self.evaluation, text="开始检测后查看指标、扰动覆盖和场景依据。",
                                        style="White.TLabel", wraplength=790)
        self.quality_detail.pack(fill="x", pady=(10, 0))
        self.quality_notes = {}
        self.quality_table.bind("<<TreeviewSelect>>", self.show_quality_note)

    def browse_protocol(self):
        selected = filedialog.askopenfilename(title="选择重复采集评价文件", filetypes=[("JSON", "*.json")])
        if selected:
            self.protocol_path = Path(selected)
            name = self.protocol_path.name
            if len(name) > 28:
                name = name[:25] + "…"
            self.protocol_label.set(f"下次检测使用 {name}")

    def clear_protocol(self):
        self.protocol_path = None
        self.protocol_label.set("重复采集评价文件（可选）")

    def update_quality_view(self):
        self.quality_table.delete(*self.quality_table.get_children())
        self.quality_notes.clear()
        if self.quality is None:
            self.quality_detail.configure(text="开始检测后查看指标、扰动覆盖和场景依据。")
            return
        view = self.quality_view.get()
        if view == '数据标签与说明':
            rows = self.quality.get('label_rows') or [('数据标签', '原格式数据源', '选择 standardized 目录后，此处显示索引与实验说明。')]
        elif view == "论文分组对照":
            mapping = self.quality.get("paper_mapping", [])
            if mapping:
                rows = [(row["group"], row["status"], f"{row['local']}。{row['note']}")
                        for row in mapping]
            else:
                rows = [("论文分组对照", "未提供",
                         "当前数据源没有论文三类挑战的对照信息。MIM 与 FAMOS 的同类统计见「质量指标」中的 Intra-HD / Inter-HD 行。")]
        elif view == "场景评析":
            rows = [(row["scenario"], row["status"], row["reason"]) for row in self.quality["scenes"]]
        elif view == "扰动评价":
            rows = []
            for group in self.quality["robustness"]:
                coverage = f"{group['n']}/{group['expected']} 对"
                value = f"{coverage} · 平均 HD {group['mean']:.4f}" if group["n"] else f"{coverage} · 未估计"
                note = f"{group['method']}。"
                if group["n"]:
                    note += f"P95 HD {group['p95']:.4f}。均值仅汇总成功的配对。"
                if group["failed"]:
                    note += f"未通过 {group['failed']} 对，详情见本次结果文件。"
                rows.append((f"条件 {group['condition']} · {group['label']}", value, note))
            if not rows and "source_metrics" in self.quality:
                rows.append(("采集扰动", "暂无独立扰动协议", "该来源的实验分组和比较结果见“质量指标”。"))
            elif not rows:
                protocol = self.quality["protocol"]
                if "cross_camera_hd" in protocol:
                    stats = protocol["cross_camera_hd"]["genuine"]
                    rows.append((protocol["condition"], f"{stats['n']} 对同样本 · 平均 HD {stats['mean']:.4f}",
                                 "按样本编号配对 Camera 1 A 与 Camera 2 B/C。误判率见“质量指标”。"))
                else:
                    rows.append((protocol["condition"], "同相机重复采集",
                                 "A/B/C 的重复采集结果见“质量指标”。跨相机评价可选择 FAMOS Camera 1 → 2。"))
        else:
            rows = self.quality.get("source_metrics")
            if rows is None:
                rows = metric_rows(self.quality)
        for name, value, note in rows:
            item = self.quality_table.insert("", "end", values=(name, value))
            self.quality_notes[item] = note
        first = self.quality_table.get_children()[0]
        self.quality_table.selection_set(first)
        self.show_quality_note()

    def show_quality_note(self, _event=None):
        selection = self.quality_table.selection()
        if selection:
            note = self.quality_notes.get(selection[0], "")
            self.quality_detail.configure(text=note[:800] + ('\n内容较长，完整说明请查看数据说明或结果文件。' if len(note) > 800 else ''))

    def start(self):
        if self.running:
            return
        selected = self.data_path.get().strip()
        if not selected:
            messagebox.showerror('尚未选择数据', '请先选择数据源或浏览到数据集目录。')
            return
        data = Path(selected)
        if not data.is_dir():
            messagebox.showerror('数据目录无效', '请选择数据集文件夹。')
            return
        self.detect_standardized()
        self.book.select(self.general)
        self.general.extract(data)

    def start_protocol(self):
        if self.running:
            return
        data = Path(self.data_path.get().strip())
        if not data.is_dir():
            messagebox.showerror("数据目录无效", "请选择与所选数据源对应的目录。")
            return
        self.detect_standardized()
        self.refresh_import_cameras()
        imported_camera = self.import_camera.get()
        if self.dataset.get() == LABELED_SOURCE and not imported_camera:
            messagebox.showerror("请选择已导入的数据集", "请先点击“导入图片集…”，或浏览到包含 labels.db 的数据集目录。")
            return
        stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
        output = ROOT / "results" / "app_runs" / stamp
        self.running = True
        self.run_button.configure(state="disabled")
        self.source_choice.configure(state="disabled")
        self.import_button.configure(state="disabled")
        self.camera_choice.configure(state="disabled")
        self.progress.configure(value=0)
        self.status.set("正在核对数据并提取指纹…")
        protocol_path = self.protocol_path
        source = self.dataset.get()

        def worker():
            try:
                def progress(done, total, label):
                    self.messages.put(("progress", done, total, label))

                if standardized_kind(data):
                    summary = run_standardized(data, output, progress=progress, protocol_path=protocol_path)
                elif source == MIM_SOURCE:
                    summary = run(data, output, protocol_path=protocol_path, progress=progress)
                elif source in FAMOS_MODES:
                    camera, probe_camera = FAMOS_MODES[source]
                    summary = run_famos(data, output, progress=progress, camera=camera, probe_camera=probe_camera)
                elif source == LABELED_SOURCE:
                    summary = run_labeled(data, output, progress=progress, camera=imported_camera)
                else:
                    reader = {HYPER_SOURCE: run_hyper, FIBER_SOURCE: run_fiber}[source]
                    summary = reader(data, output, progress=progress)
                self.messages.put(("done", output, summary))
            except Exception as exc:
                self.messages.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            while True:
                item = self.messages.get_nowait()
                if item[0] == "progress":
                    self.progress.configure(value=item[1], maximum=item[2])
                    self.status.set(item[3])
                elif item[0] == "done":
                    self.show_result(item[1], item[2])
                elif item[0] == "error":
                    self.running = False
                    self.run_button.configure(state="normal")
                    self.source_choice.configure(state="readonly")
                    self.import_button.configure(state="normal")
                    self.camera_choice.configure(state="readonly")
                    self.status.set("检测失败，请查看提示。")
                    messagebox.showerror("检测失败", item[1])
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def show_result(self, output: Path, summary: dict):
        self.running = False
        self.result_dir = output
        self.result_kind = summary.get("dataset_kind", "mim")
        is_famos = self.result_kind == "famos"
        self.result_source = Path(summary["input_data_path"])
        with (output / "condition_comparison.csv").open(encoding="utf-8-sig", newline="") as handle:
            self.comparison_info = {row["device"]: row for row in csv.DictReader(handle)}
        self.preview_bitstreams.clear()
        fingerprints_path = output / "fingerprints.csv"
        preview_source = (("response_id", None, tuple(self.comparison_info)) if summary.get('standardized_input') and self.result_kind == 'zenodo_hyper' else
                          ("sample_id", "acquisition", tuple(self.comparison_info)) if self.result_kind == "labeled_images"
                          else FINGERPRINT_PREVIEW_SOURCES.get(self.result_kind))
        if preview_source and fingerprints_path.is_file():
            id_column, round_column, ids = preview_source
            with fingerprints_path.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    if row[id_column] in ids:
                        bitstream = row["bitstream"]
                        if len(bitstream) == FINGERPRINT_PREVIEW_COLUMNS ** 2 and set(bitstream) <= {"0", "1"}:
                            acquisition = row[round_column] if round_column else None
                            self.preview_bitstreams[row[id_column], acquisition] = bitstream
        self.run_button.configure(state="normal")
        self.source_choice.configure(state="readonly")
        self.import_button.configure(state="normal")
        self.camera_choice.configure(state="readonly")
        self.folder_button.configure(state="normal")
        self.report_button.configure(state="normal")
        if summary.get('standardized_input'):
            self.metadata_button.pack(side='left', padx=(10, 0))
        else:
            self.metadata_button.pack_forget()
        self.progress.configure(value=self.progress["maximum"])
        count = summary.get("record_count", summary.get("image_count"))
        unit = "条响应" if "record_count" in summary else "张图像"
        self.status.set(f"检测完成：{count} {unit}，结果已保存。")
        self.quality = summary.get("quality")
        if "overview_metrics" in summary:
            overview = summary["overview_metrics"]
            if self.result_kind == "labeled_images":
                self.explain.configure(text=f"本次仅使用 {summary['camera']}：{summary['development_count']} 个开发实物确定阈值，"
                                       f"{summary['evaluation_count']} 个留出实物测试。全图统一缩放，不自动定位或配准。")
            else:
                self.explain.configure(text="各实验分组的依据与适用范围见“指标与场景”。")
            self.condition_label.pack_forget()
            self.condition_choice.pack_forget()
            if self.result_kind == "labeled_images":
                self.condition_label.configure(text="拍摄轮次")
                self.condition_label.pack(side="left", padx=(0, 8))
                self.condition_choice.configure(values=summary["rounds"], state="readonly", width=10)
                self.condition_choice.pack(side="left")
                self.condition.set(summary["rounds"][0])
        elif is_famos:
            protocol = self.quality["protocol"]
            cross = protocol.get("cross_camera_hd")
            if cross:
                metrics = (cross["genuine"]["mean"], cross["impostor"]["mean"], protocol["threshold"])
                captions = CROSS_CAPTIONS
            else:
                metrics = (protocol["intra_hd"]["mean"], protocol["inter_hd"]["mean"], protocol["threshold"])
                captions = FAMOS_CAPTIONS
            overview = list(zip(captions, (f"{value:.4f}" for value in metrics)))
            self.explain.configure(text=f"{summary['development_count']} 个开发样本确定阈值，"
                                   f"{summary['evaluation_count']} 个留出样本评价。FAR/FRR 见“质量指标”。")
            self.condition_label.pack_forget()
            self.condition_choice.pack_forget()
        else:
            metrics = tuple(summary[key]["mean"] for key in ("same_device_cross_condition",
                            "different_device_condition_1", "different_device_condition_3"))
            overview = list(zip(MIM_CAPTIONS, (f"{value:.4f}" for value in metrics)))
            self.explain.configure(text="条件 1 为明场参考图，条件 3 用于考察相机噪声。两组配对用于一致性分析。")
            self.condition_label.pack(side="left", padx=(0, 8))
            self.condition_choice.pack(side="left")
            self.condition_choice.configure(state="readonly")
            self.condition_choice.configure(values=MIM_CONDITIONS, width=18)
            self.condition_label.configure(text="采集条件")
            self.condition.set(MIM_CONDITIONS[0])
        for caption, variable, (name, value) in zip(self.metric_captions, self.metric_vars, overview):
            caption.set(name)
            variable.set(value)
        self.device_label.configure(text=SAMPLE_LABELS[self.dataset.get()])
        state = "normal" if is_famos or self.result_kind in ("zenodo_hyper", "labeled_images") else "readonly"
        self.device_choice.configure(values=list(self.comparison_info), state=state, width=22 if self.result_kind == "zenodo_fiber" else 12)
        if self.sample.get() not in self.comparison_info:
            self.sample.set(next(iter(self.comparison_info)))
        with Image.open(output / "distance_distribution.png") as image:
            image.thumbnail((850, 255))
            self.plot_image = ImageTk.PhotoImage(image.copy())
        self.plot_label.configure(image=self.plot_image, text="")
        self.update_preview()
        self.update_quality_view()
        self.book.select(self.overview)

    def update_preview(self, *, fiber_extraction=False):
        self.fingerprint_panel.pack_forget()
        self.famos_fingerprint_panel.pack_forget()
        self.fiber_extraction_button.pack_forget()
        self.fiber_extraction_visible = False
        self.preview_label.pack(side="left", anchor="nw")
        if self.result_dir is None:
            return
        device = self.sample.get().strip()
        if self.result_kind == "labeled_images":
            device = device.upper()
            row = self.comparison_info.get(device)
            if row is None:
                self.sample_info.configure(text="请选择或输入本数据集中的实物编号，按 Enter 查看。")
                self.preview_label.configure(image="", text="")
                return
            captures = json.loads(row["captures_json"])
            capture = next((item for item in captures if item["round"] == self.condition.get()), captures[0])
            try:
                image = labeled_preview(self.result_source / capture["path"])
            except (OSError, ValueError) as exc:
                self.sample_info.configure(text=f"原图读取失败：{exc}")
                self.preview_label.configure(image="", text="")
                return
            partition = "留出集" if row["partition"] == "evaluation" else "开发集"
            self.sample_info.configure(text=f"{device} · {partition} · {capture['camera']} · {capture['round']} 轮\n"
                                       "全图转灰度、缩放至 128×128、去均值后做 DCT；取 256 个系数，≥0 记 1，否则记 0。")
            self.preview_image = ImageTk.PhotoImage(image)
            self.preview_label.configure(image=self.preview_image, text="")
            bitstream = self.preview_bitstreams.get((device, capture["round"]))
            if bitstream:
                self.show_fingerprint(bitstream)
            return
        if self.result_kind in ("zenodo_hyper", "zenodo_fiber"):
            device = device.upper() if self.result_kind == "zenodo_hyper" else device
            row = self.comparison_info.get(device)
            if row is None:
                self.sample_info.configure(text="请输入有效响应编号，例如 L01-C001，按 Enter 查看。")
                self.preview_label.configure(image="", text="")
                return
            bitstream = None
            highlight_first = 0
            try:
                if self.result_kind == "zenodo_hyper":
                    image = hyper_preview(self.result_source, row)
                    pairing = f"探测挑战 {row['challenge']}" if row["challenge"] else "挑战编号映射待核实"
                    note = f"{device} · 变换级别 {row['level']} · {pairing}"
                    bitstream = self.preview_bitstreams.get((device, None))
                    if bitstream:
                        note += "\n从右侧散斑图的 256 个固定像素取值。亮度达到抽样中位数记为 1，其余记为 0。"
                else:
                    previews = self.result_dir / "previews"
                    trace_bits = self.preview_bitstreams.get((device, "1"))
                    extraction_plot = previews / FIBER_EXTRACTION_PREVIEW
                    can_show_extraction = (
                        device == FIBER_EXTRACTION_GROUP and trace_bits is not None and extraction_plot.is_file()
                    )
                    show_extraction = can_show_extraction and fiber_extraction
                    path = extraction_plot if show_extraction else previews / row["preview"]
                    with Image.open(path) as stored:
                        image = stored.copy()
                    note = f"{device} · {row['measurements']} 条签名 · {row['description']}"
                    if can_show_extraction:
                        self.fiber_extraction_button.configure(
                            text="返回完整光谱" if show_extraction else "查看 Trace 1 指纹提取")
                        self.fiber_extraction_button.pack(side="left")
                    if show_extraction:
                        self.fiber_extraction_visible = True
                        bitstream = trace_bits
                        highlight_first = 4
                        note = (f"{device} · Trace 1 · 前 8 段示意，橙线表示各段均值。\n"
                                "每两段比较一次。后段均值高于前段记 1，否则记 0。橙框对应前 4 位。")
            except (OSError, ValueError) as exc:
                self.sample_info.configure(text=f"预览读取失败：{exc}")
                self.preview_label.configure(image="", text="")
                return
            self.sample_info.configure(text=note)
            if bitstream:
                image.thumbnail((650, 202 if self.fiber_extraction_visible else 210))
            else:
                image.thumbnail((850, 340))
            self.preview_image = ImageTk.PhotoImage(image)
            self.preview_label.configure(image=self.preview_image, text="")
            if bitstream:
                self.show_fingerprint(bitstream, highlight_first=highlight_first)
            return
        device = device.upper()
        if self.result_kind == "famos":
            row = self.comparison_info.get(device)
            if row is None:
                self.sample_info.configure(text="请输入有效样本编号，例如 K0001，按 Enter 查看。")
                self.preview_label.configure(image="", text="")
                return
            partition = "留出集" if row["partition"] == "evaluation" else "开发集"
            note = (f"{device} · {partition}    A–B HD {float(row['hd_AB']):.4f}    "
                    f"A–C HD {float(row['hd_AC']):.4f}    B–C HD {float(row['hd_BC']):.4f}")
            bitstreams = {name: self.preview_bitstreams.get((device, name)) for name in ROUNDS}
            try:
                if all(bitstreams.values()):
                    tiles = list(sample_preview_tiles(self.result_source, row))
                    self.show_famos_fingerprints(tiles, bitstreams)
                    self.sample_info.configure(text=note + "\nDCT 系数大于等于 0 记为 1，小于 0 记为 0。指纹按行读取。")
                    return
                image = sample_preview(self.result_source, row)
            except OSError as exc:
                self.sample_info.configure(text=f"原图读取失败：{exc}")
                self.preview_label.configure(image="", text="")
                return
            self.sample_info.configure(text=note)
            image.thumbnail((850, 340))
            self.preview_image = ImageTk.PhotoImage(image)
            self.preview_label.configure(image=self.preview_image, text="")
            return
        selected = self.condition.get()
        condition = {MIM_CONDITIONS[0]: "1", MIM_CONDITIONS[1]: "3"}.get(selected)
        preview_name = f"condition_{condition}_{device}.png" if condition else f"difference_{device}.png"
        path = self.result_dir / "previews" / preview_name
        bitstream = self.preview_bitstreams.get((device, condition))
        row = self.comparison_info.get(device)
        note = ""
        if row:
            note = (
                f"{device} 基准/噪声图比较：ROI 平均像素差 {float(row['roi_mean_absolute_pixel_difference']):.2f}/255；"
                f"黑斑掩膜变化 {float(row['mask_changed_fraction'])*100:.2f}%；"
                f"指纹汉明距离 {float(row['fingerprint_hd']):.4f}。指纹距离为 0 不表示原图相同。"
            )
        if bitstream:
            note += "\n黑斑掩膜分成 16×16 格，黑斑占比排名前 128 格记为 1，其余记为 0。按行读取即为比较用的指纹。"
        self.sample_info.configure(text=note)
        with Image.open(path) as image:
            image.thumbnail((600, 440) if bitstream else (990, 440))
            self.preview_image = ImageTk.PhotoImage(image.copy())
        self.preview_label.configure(image=self.preview_image, text="")
        if bitstream:
            self.show_fingerprint(bitstream)

    def open_folder(self):
        if self.result_dir:
            os.startfile(self.result_dir)

    def open_metadata(self):
        if self.result_source and (self.result_source / 'README.md').is_file():
            os.startfile(self.result_source / 'README.md')

    def open_report(self):
        if self.result_dir:
            os.startfile(self.result_dir / "report.md")


if __name__ == "__main__":
    PufApp().mainloop()
