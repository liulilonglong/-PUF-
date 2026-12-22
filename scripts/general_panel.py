"""Two explicit stages: record coverage, then user-configured label statistics."""
import json
import os
import queue
import re
import threading
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from PIL import Image, ImageTk

from .general_analysis import prepare, calculate, pairing_plan, PAIR_MODES, READY, UNKNOWN, label_value
from . import fingerprint_store, processing_config
from .fingerprint_library_dialog import FingerprintLibraryDialog
from .analysis_labels import EXPERIMENT_FIELDS, ALGORITHM_FIELDS, available_fields, field_label
from .kimi_dialog import KimiUI


FIELD_NAMES = {'entity_id':'实物身份', 'condition_id':'实验条件', 'camera':'相机', 'round':'采集轮次',
    'processing_config_id':'处理配置ID','processing_name':'处理配置名称','source_record_id':'源记录ID',
    'processing_threshold_offset':'MIM阈值偏移','processing_dct_threshold':'DCT判位阈值',
    'processing_hyper_seed':'Hyper抽样种子','processing_fiber_threshold':'光谱均值差阈值',
    'illumination_mode':'成像模式', 'feature_algorithm':'特征算法版本',
    'level_id':'变换级别', 'response_number_original':'原响应编号', 'author_group':'作者分组',
    'medium':'样品介质', 'source_variant':'作者子组', 'concentration_group_index':'浓度组编号',
    'concentration_value':'第一浓度值', 'concentration_value_second':'第二浓度值',
    'physical_device_id':'物理器件身份', 'image_role':'图片用途', 'data_role':'数据角色'}


def brief(values, limit=6):
    """Compact a filter value list for one-line display; full list stays in the dialog."""
    values = [str(v) for v in values]
    if not values:return '空'
    if len(values) <= limit:return '、'.join(values)
    parts = [re.match(r'^(.*?)(\d+)$', v) for v in values]
    if all(parts) and len({m.group(1) for m in parts}) == 1:
        numbers = sorted(int(m.group(2)) for m in parts)
        if numbers == list(range(numbers[0], numbers[0] + len(numbers))):
            prefix = parts[0].group(1)
            return f'{prefix}{numbers[0]}–{prefix}{numbers[-1]}（{len(numbers)} 个）'
    return '、'.join(values[:limit]) + f' …（共 {len(values)} 个）'


class GeneralPanel(ttk.Frame):
    def __init__(self, master, app, root):
        super().__init__(master, style='White.TFrame', padding=14)
        self.app, self.root = app, Path(root)
        self.features, self.fields, self.filters, self.plan = None, [], {}, None
        self.messages = queue.Queue()
        self.processing_options=dict(processing_config.DEFAULT_OPTIONS)
        self.database_path=fingerprint_store.DEFAULT_DB
        self.mode = tk.StringVar()
        self.threshold = tk.StringVar()
        self.unknown = tk.BooleanVar(value=False)
        self.allow_mixed=tk.BooleanVar(value=False)
        self.coverage = tk.StringVar(value='首次使用指纹库为空。先导入源数据，再提取并入库；此阶段不计算指标。')
        self.group_text = tk.StringVar(value='尚未选择分组标签')
        self.filter_text = tk.StringVar(value='不过滤（全部记录）')
        self.preview_text = tk.StringVar(value='选择标签与配对方式后，先预览将纳入哪些记录和多少对。')
        ttk.Label(self, textvariable=self.coverage, wraplength=950, style='White.TLabel').pack(fill='x', pady=(0,8))
        library=ttk.Frame(self,style='White.TFrame');library.pack(fill='x',pady=(0,6))
        self.library_buttons=[]
        for title,command in [('打开已入库指纹…',self.open_library),('提取设置…',self.configure_processing)]:
            button=ttk.Button(library,text=title,command=command);button.pack(side='left',padx=(0,8));self.library_buttons.append(button)
        self.settings_text=tk.StringVar(value='下次提取：默认配置')
        ttk.Label(library,textvariable=self.settings_text,style='White.TLabel').pack(side='left')
        self.tabs = ttk.Notebook(self); self.tabs.pack(fill='both',expand=True)
        records = ttk.Frame(self.tabs,style='White.TFrame',padding=8)
        stats = ttk.Frame(self.tabs,style='White.TFrame',padding=8)
        self.tabs.add(records,text='逐条提取状态'); self.tabs.add(stats,text='选择标签并统计')
        controls=ttk.Frame(records,style='White.TFrame');controls.pack(fill='x',pady=(0,6))
        self.status_filter=tk.StringVar(value='全部')
        select=ttk.Combobox(controls,textvariable=self.status_filter,values=('全部','成功','失败','尚不支持','非响应数据'),state='readonly',width=12)
        select.pack(side='left');select.bind('<<ComboboxSelected>>',lambda e:self.render_records())
        ttk.Label(controls,text='双击记录查看完整标签、原因和指纹。',style='White.TLabel').pack(side='left',padx=12)
        self.files_button=ttk.Button(controls,text='打开提取结果',command=self.open_features,state='disabled');self.files_button.pack(side='right')
        self.experiment_button=ttk.Button(controls,text='查看数据说明',command=self.open_experiment,state='disabled');self.experiment_button.pack(side='right',padx=8)
        area=ttk.Frame(records);area.pack(fill='both',expand=True)
        self.table=ttk.Treeview(area,columns=('id','status','reason'),show='headings')
        for name,text,width in [('id','记录',260),('status','提取状态',90),('reason','原因 / 预处理',560)]:
            self.table.heading(name,text=text);self.table.column(name,width=width,minwidth=65)
        scroll=ttk.Scrollbar(area,orient='vertical',command=self.table.yview);self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(side='left',fill='both',expand=True);scroll.pack(side='right',fill='y')
        self.table.bind('<Double-1>',self.show_record)
        self.rows_by_iid={}
        self.edit_widgets=[]
        line=ttk.Frame(stats,style='White.TFrame');line.pack(fill='x',pady=3)
        button=ttk.Button(line,text='选择分组标签…',command=self.choose_fields);button.pack(side='left')
        self.edit_widgets.append(button)
        ttk.Label(line,textvariable=self.group_text,style='White.TLabel',wraplength=680).pack(side='left',padx=10)
        line=ttk.Frame(stats,style='White.TFrame');line.pack(fill='x',pady=3)
        button=ttk.Button(line,text='设置过滤条件…',command=self.choose_filters);button.pack(side='left')
        self.edit_widgets.append(button)
        ttk.Label(line,textvariable=self.filter_text,style='White.TLabel',wraplength=680).pack(side='left',padx=10)
        line=ttk.Frame(stats,style='White.TFrame');line.pack(fill='x',pady=3)
        ttk.Label(line,text='配对方式',style='White.TLabel').pack(side='left')
        self.mode_choice=ttk.Combobox(line,textvariable=self.mode,values=PAIR_MODES,state='readonly',width=30)
        self.mode_choice.pack(side='left',padx=8);self.mode_choice.bind('<<ComboboxSelected>>',lambda e:self.invalidate_plan())
        self.edit_widgets.append(self.mode_choice)
        ttk.Label(line,text='阈值（可留空）',style='White.TLabel').pack(side='left')
        entry=ttk.Entry(line,textvariable=self.threshold,width=8);entry.pack(side='left',padx=6);self.edit_widgets.append(entry)
        check=ttk.Checkbutton(line,text='缺失标签合并为未知组',variable=self.unknown,command=self.invalidate_plan)
        check.pack(side='left',padx=8);self.edit_widgets.append(check)
        mixed=ttk.Checkbutton(stats,text='允许跨处理配置比较（同码长；结果记录不同提取方法）',variable=self.allow_mixed,command=self.invalidate_plan)
        mixed.pack(anchor='w',pady=3);self.edit_widgets.append(mixed)
        self.threshold.trace_add('write',lambda *_:self.invalidate_plan())
        line=ttk.Frame(stats,style='White.TFrame');line.pack(fill='x',pady=(8,4))
        self.preview_button=ttk.Button(line,text='2 预览配对',command=self.preview_plan,state='disabled');self.preview_button.pack(side='left')
        self.calc_button=ttk.Button(line,text='3 计算指标',command=self.compute,state='disabled');self.calc_button.pack(side='left',padx=8)
        self.report_button=ttk.Button(line,text='打开本次报告',command=self.open_report,state='disabled');self.report_button.pack(side='right')
        self.plot_button=ttk.Button(line,text='查看分布图',command=self.open_plot,state='disabled');self.plot_button.pack(side='right',padx=8)
        self.edit_widgets.append(self.preview_button)
        ttk.Label(stats,textvariable=self.preview_text,style='White.TLabel',wraplength=920).pack(fill='x',pady=(0,8))
        result_area=ttk.Frame(stats,style='White.TFrame');result_area.pack(fill='both',expand=True)
        self.result=ttk.Treeview(result_area,columns=('metric','value'),show='headings',height=6)
        self.result.heading('metric',text='指标');self.result.heading('value',text='本次所选方案的结果')
        self.result.column('metric',width=220);self.result.column('value',width=600)
        result_scroll=ttk.Scrollbar(result_area,orient='vertical',command=self.result.yview)
        self.result.configure(yscrollcommand=result_scroll.set)
        self.result.pack(side='left',fill='both',expand=True);result_scroll.pack(side='right',fill='y')
        self.report_path=None
        self.ai=KimiUI(self,library,line)
        self.after(100,self.poll)

    def invalidate_plan(self):
        self.plan=None
        if hasattr(self,'ai'):self.ai.invalidate()
        self.calc_button.configure(state='disabled')
        self.report_button.configure(state='disabled')
        self.plot_button.configure(state='disabled')
        self.result.delete(*self.result.get_children())
        self.preview_text.set('方案已变更，请重新预览配对；尚未计算指标。')
        if self.features:
            self.coverage.set(f"提取覆盖 {len(self.features['records'])} 条："+'；'.join(f'{k} {v}' for k,v in self.features['coverage'].items())+'。当前方案尚未计算指标。')

    def reset(self):
        self.features=None;self.fields=[];self.filters={}
        self.report_path=None
        self.threshold.set('');self.unknown.set(False);self.allow_mixed.set(False);self.status_filter.set('全部')
        for child in list(self.winfo_children()):
            if isinstance(child,tk.Toplevel):child.destroy()
        while True:
            try:self.messages.get_nowait()
            except queue.Empty:break
        self.table.delete(*self.table.get_children());self.rows_by_iid.clear()
        self.group_text.set('尚未选择分组标签');self.filter_text.set('不过滤（全部记录）');self.mode.set('')
        self.invalidate_plan();self.preview_button.configure(state='disabled');self.files_button.configure(state='disabled')
        self.experiment_button.configure(state='disabled')
        self.coverage.set('先导入源数据，再提取并入库。已有自己导入的指纹时，可打开已入库指纹。')
        self.preview_text.set('选择标签与配对方式后，先预览将纳入哪些记录和多少对。')
        self.tabs.select(0)
        self.table.yview_moveto(0);self.result.yview_moveto(0)

    def reset_store_selection(self):
        self.processing_options=dict(processing_config.DEFAULT_OPTIONS)
        self.database_path=fingerprint_store.DEFAULT_DB
        self.settings_text.set('下次提取：默认配置')

    def busy(self, value):
        self.app.running=value
        if value:self.ai.button.configure(state='disabled')
        self.app.run_button.configure(state='disabled' if value else 'normal')
        self.app.source_choice.configure(state='disabled' if value else 'readonly')
        self.app.import_button.configure(state='disabled' if value else 'normal')
        self.app.clear_button.configure(state='disabled' if value else 'normal')
        self.app.entry.configure(state='disabled' if value else 'normal')
        self.app.browse_button.configure(state='disabled' if value else 'normal')
        for button in self.library_buttons:button.configure(state='disabled' if value else 'normal')
        for widget in self.edit_widgets:
            widget.configure(state='disabled' if value else 'readonly' if widget is self.mode_choice else 'normal')
        self.calc_button.configure(state='disabled')

    def extract(self,source):
        if self.app.running:return
        settings=dict(self.processing_options);database=self.database_path
        self.reset();self.busy(True)
        output=self.root/'results'/'feature_runs'/datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f')
        self.app.status.set('正在按配置提取并写入指纹库；不计算指标…')
        def worker():
            try:
                value=prepare(source,output,progress=lambda d,t,l:self.messages.put(('progress',(d,t,l))),options=settings,database_path=database)
                self.messages.put(('features',value))
            except Exception as exc:self.messages.put(('error',str(exc)))
        threading.Thread(target=worker,daemon=True).start()

    def open_library(self):
        if not self.app.running:FingerprintLibraryDialog(self,self.load_library_features,self.database_path)

    def load_library_features(self,value):
        self.database_path=Path(value['database_path'])
        self.app.show_fingerprint_source(value['kind'],value['source'])
        self.messages.put(('features',value))

    def import_old(self):
        if self.app.running:return
        selected=filedialog.askopenfilename(parent=self,title='导入旧提取结果',filetypes=[('提取结果features.json','features.json'),('JSON','*.json')])
        if not selected:return
        self.busy(True)
        def worker():
            try:
                value=fingerprint_store.import_legacy(selected,self.database_path)
                self.messages.put(('legacy_loaded',value))
            except Exception as exc:self.messages.put(('error',str(exc)))
        threading.Thread(target=worker,daemon=True).start()

    def configure_processing(self):
        if self.app.running:return
        window=tk.Toplevel(self);window.title('提取处理配置');window.geometry('690x390');window.transient(self.app);window.grab_set()
        ttk.Label(window,text='默认值保持原算法。更改参数后，重新提取会保存为新版本，不覆盖旧指纹。',wraplength=650).grid(row=0,column=0,columnspan=2,padx=16,pady=14)
        fields=[('name','配置名称'),('mim_threshold_offset','MIM：Otsu阈值偏移（-64～64灰度值，默认0）'),
                ('dct_threshold','FAMOS/自定义DCT：判位阈值（默认0）'),('hyper_seed','Hyper：固定抽样随机种子（默认8377156）'),
                ('fiber_difference_threshold','Fiber：后段均值－前段均值的判位阈值（默认0）')]
        variables={}
        for i,(key,title) in enumerate(fields,1):
            ttk.Label(window,text=title).grid(row=i,column=0,sticky='w',padx=16,pady=6)
            variable=tk.StringVar(value=str(self.processing_options[key]));variables[key]=variable
            ttk.Entry(window,textvariable=variable,width=22).grid(row=i,column=1,padx=16,pady=6)
        def save():
            try:self.processing_options=processing_config.options({k:v.get() for k,v in variables.items()})
            except ValueError as exc:messagebox.showerror('参数无效',str(exc),parent=window);return
            self.settings_text.set('下次提取配置：'+self.processing_options['name']);window.destroy()
        ttk.Label(window,text='参数只作用于对应数据类型；配置详情、代码校验值和软件版本会一并入库。',wraplength=650).grid(row=6,column=0,columnspan=2,padx=16,pady=12)
        ttk.Button(window,text='用于下次提取',command=save).grid(row=7,column=1,pady=8)

    def render_records(self):
        self.table.delete(*self.table.get_children());self.rows_by_iid.clear()
        if not self.features:return
        for i,row in enumerate(self.features['records']):
            if self.status_filter.get() not in ('全部',row['status']):continue
            iid=str(i);self.rows_by_iid[iid]=row
            self.table.insert('', 'end',iid=iid,values=(row['record_id'],row['status'],row['reason'] or row['preprocessing'] or row['algorithm']))

    def available_fields(self):
        if not self.features:return []
        return available_fields(self.features['records'])

    def label(self,f):return field_label(f)

    def choose_fields(self):
        if not self.features:
            messagebox.showinfo('请先提取','请先点击顶部“1 提取并入库”。');return
        window=tk.Toplevel(self);window.title('选择分组标签');window.geometry('650x440');window.transient(self.app);window.grab_set()
        ttk.Label(window,text='只选择实验条件和算法条件；多选按住Ctrl。实物身份用于区分同一样品。').pack(pady=10)
        area=ttk.Frame(window);area.pack(fill='both',expand=True,padx=16)
        fields=self.available_fields()
        boxes=[]
        for title,definitions in [('实验条件',EXPERIMENT_FIELDS),('算法条件',ALGORITHM_FIELDS)]:
            column=ttk.Frame(area);column.pack(side='left',fill='both',expand=True,padx=4)
            ttk.Label(column,text=title).pack(anchor='w',pady=(0,6))
            box=tk.Listbox(column,selectmode='extended',exportselection=False)
            subset=[f for f in fields if f in definitions]
            for i,f in enumerate(subset):
                box.insert('end',definitions[f])
                if f in self.fields:box.selection_set(i)
            box.pack(fill='both',expand=True);boxes.append((box,subset))
        def confirm():
            self.fields=[subset[i] for box,subset in boxes for i in box.curselection()]
            self.group_text.set(' ＋ '.join(self.label(f) for f in self.fields) or '尚未选择分组标签')
            self.invalidate_plan();window.destroy()
        ttk.Button(window,text='使用所选标签',command=confirm).pack(pady=12)

    def choose_filters(self):
        if not self.features:
            messagebox.showinfo('请先提取','请先点击顶部“1 提取并入库”。');return
        window=tk.Toplevel(self);window.title('设置过滤条件');window.geometry('650x490');window.transient(self.app);window.grab_set()
        ttk.Label(window,text='同一字段多值为“或”；不同字段为“且”。不添加条件即不过滤。').pack(pady=10)
        field_map={self.label(f):f for f in self.available_fields()}
        field=tk.StringVar();combo=ttk.Combobox(window,textvariable=field,values=list(field_map),state='readonly');combo.pack(fill='x',padx=16)
        box=tk.Listbox(window,selectmode='extended',exportselection=False);box.pack(fill='both',expand=True,padx=16,pady=8)
        values=[];draft={k:set(v) for k,v in self.filters.items()}
        current=tk.StringVar();ttk.Label(window,textvariable=current,wraplength=610).pack(fill='x',padx=16)
        def refresh(e=None):
            selected_field=field_map.get(field.get())
            values.clear();values.extend(sorted({label_value(r['labels'].get(selected_field)) for r in self.features['records']}))
            box.delete(0,'end')
            for i,v in enumerate(values):
                box.insert('end',v)
                if v in draft.get(selected_field,set()):box.selection_set(i)
        def describe():current.set('当前条件：'+('; '.join(f'{self.label(k)} ∈ {sorted(v)}' for k,v in draft.items()) or '不过滤'))
        def add():
            selected_field=field_map.get(field.get())
            if not selected_field:return
            chosen={values[i] for i in box.curselection()}
            if chosen:draft[selected_field]=chosen
            else:draft.pop(selected_field,None)
            describe()
        def clear():draft.clear();describe();refresh()
        def confirm():
            self.filters={k:sorted(v) for k,v in draft.items()}
            self.filter_text.set('; '.join(f'{self.label(k)}∈{v}' for k,v in self.filters.items()) or '不过滤（全部记录）')
            self.invalidate_plan();window.destroy()
        combo.bind('<<ComboboxSelected>>',refresh);describe()
        if field_map:combo.current(0);refresh()
        line=ttk.Frame(window);line.pack(fill='x',padx=16,pady=12)
        ttk.Button(line,text='添加/更新此字段',command=add).pack(side='left')
        ttk.Button(line,text='清除全部过滤',command=clear).pack(side='left',padx=8)
        ttk.Button(line,text='使用上述条件',command=confirm).pack(side='right')

    def parameters(self):
        text=self.threshold.get().strip()
        threshold=float(text) if text else None
        if threshold is not None and not 0<=threshold<=1:raise ValueError('阈值必须在0～1之间')
        return list(self.fields),{k:list(v) for k,v in self.filters.items()},self.mode.get(),self.unknown.get(),threshold,self.allow_mixed.get()

    def preview_plan(self):
        if not self.features:return
        try:
            params=self.parameters();fields,filters,mode,unknown,threshold,mixed=params
            self.features=fingerprint_store.refresh_selection(self.features)
            _,_,plan=pairing_plan(self.features['records'],fields,filters,mode,unknown,mixed)
        except (ValueError,TypeError) as exc:
            messagebox.showerror('方案尚未就绪',str(exc));return
        self.plan=params
        self.preview_text.set(f"将纳入 {plan['records']} 条、{plan['groups']} 组；组内 {plan['within_pairs']:,} 对，组间 {plan['between_pairs']:,} 对。\n"
            f"排除：{plan['excluded'] or '无'}。按记录ID选首条参考；阈值：{threshold if threshold is not None else '未设，不计算FAR/FRR'}。")
        self.calc_button.configure(state='normal')

    def compute(self):
        if not self.features or self.app.running:return
        if self.plan!=self.parameters():self.invalidate_plan();return
        fields,filters,mode,unknown,threshold,mixed=self.plan
        features=self.features
        self.busy(True)
        output=self.root/'results'/'analysis_runs'/datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f')
        def worker():
            try:
                summary=calculate(features,fields,filters,mode,output,unknown,threshold,
                    progress=lambda d,t,l:self.messages.put(('progress',(d,t,l))),allow_mixed=mixed)
                self.messages.put(('calculated',(output,summary)))
            except Exception as exc:self.messages.put(('error',str(exc)))
        threading.Thread(target=worker,daemon=True).start()

    def poll(self):
        try:
            while True:
                event,value=self.messages.get_nowait()
                if event=='progress':
                    d,t,label=value;self.app.progress.configure(value=d,maximum=max(t,1));self.app.status.set(label)
                elif event=='features':
                    self.database_path=Path(value.get('database_path',self.database_path))
                    self.features=value;self.busy(False)
                    self.status_filter.set('全部');self.render_records();self.files_button.configure(state='normal');self.experiment_button.configure(state='normal')
                    self.coverage.set(f"已登记 {len(value['records'])} 条记录："+'；'.join(f'{k} {v}' for k,v in value['coverage'].items())+'。尚未计算指标。')
                    self.app.status.set('指纹已从数据库载入。请检查状态，再选择分组、过滤和配对方式。')
                    self.tabs.select(0)
                elif event=='legacy_loaded':
                    self.busy(False)
                    self.load_library_features(fingerprint_store.load_runs(value['database_path'],value['extraction_run_ids']))
                elif event=='calculated':
                    self.busy(False);self.report_path,summary=value
                    self.ai.set_result(summary,self.report_path)
                    self.coverage.set(f"提取覆盖 {len(self.features['records'])} 条："+'；'.join(f'{k} {v}' for k,v in self.features['coverage'].items())+'。下方为本次所选方案的统计。')
                    self.result.delete(*self.result.get_children())
                    for key,title in [('within_hd','标签组内 HD'),('between_hd','标签组间 HD')]:
                        stats=summary[key];text=f"{stats['mean']:.6f}（{stats['n']} 对）" if stats['n'] else '无有效配对，无法估计'
                        self.result.insert('','end',values=(title,text))
                    self.result.insert('','end',values=('比特均匀性',f"{summary['uniformity']['mean']:.4%}（逐响应平均）"))
                    self.result.insert('','end',values=('ENIB 方差模型值',str(summary['ENIB_model']['value']) if summary['ENIB_model']['value'] is not None else summary['ENIB_model']['reason']))
                    for key in ('label_far','label_frr'):
                        rate=summary[key];text=f"{rate['rate']:.4%}（{rate['errors']}/{rate['trials']}）" if rate and rate['rate'] is not None else '未设阈值或无有效配对'
                        self.result.insert('','end',values=('标签 '+key.removeprefix('label_').upper(),text))
                    self.report_button.configure(state='normal');self.plot_button.configure(state='normal');self.calc_button.configure(state='normal')
                    self.app.status.set('本次所选方案计算完成。报告与精确距离计数已保存。')
                else:
                    self.busy(False);self.app.status.set('操作未完成，请查看提示。')
                    if not self.features:self.preview_button.configure(state='disabled')
                    messagebox.showerror('操作未完成',value)
        except queue.Empty:pass
        self.after(100,self.poll)

    def show_record(self,event=None):
        if self.app.running:return
        selected=self.table.selection()
        if not selected:return
        row=self.rows_by_iid[selected[0]]
        window=tk.Toplevel(self);window.title(row['record_id']);window.geometry('760x580')
        text=tk.Text(window,height=13,wrap='word',font=('Microsoft YaHei UI',10));text.pack(fill='both',expand=True,padx=12,pady=12)
        display={k:v for k,v in row.items() if k!='bitstream'}
        labels=display.pop('labels',{})
        display['实验条件']={k:v for k,v in labels.items() if k in EXPERIMENT_FIELDS}
        display['算法条件']={k:v for k,v in labels.items() if k in ALGORITHM_FIELDS}
        display['原始字段与核查信息']={k:v for k,v in labels.items() if k not in EXPERIMENT_FIELDS and k not in ALGORITHM_FIELDS}
        display['processing_config']=self.features.get('processing_profiles',{}).get(row.get('processing_config_id'),{'provenance':'未知'})
        text.insert('1.0',json.dumps(display,ensure_ascii=False,indent=2));text.configure(state='disabled')
        if row.get('process_preview_path'):
            ttk.Button(window,text='查看暗场提取过程（原图定位、ROI、亮斑掩膜）',
                       command=lambda:os.startfile(row['process_preview_path'])).pack(pady=4)
        if row['bitstream']:
            area=ttk.Frame(window);area.pack(pady=8)
            image_path=row.get('preview_path')
            if row.get('variable') and row.get('path'):
                image_path=Path(self.features['source'])/row['path']
            if not image_path and row.get('path') and Path(row['path']).suffix.lower() in ('.png','.jpg','.jpeg','.bmp','.tif','.tiff'):
                image_path=Path(self.features['source'])/row['path']
            if image_path or row.get('archive'):
                try:
                    from io import BytesIO
                    import numpy as np
                    from PIL import ImageDraw
                    from .standardized_data import open_archive
                    raw=None
                    if not image_path:
                        with open_archive(Path(self.features['source']),row['archive']) as archive:raw=archive.read(row['member'])
                    if row.get('variable'):
                        from scipy.io import loadmat
                        mat=loadmat(BytesIO(raw) if raw else Path(self.features['source'])/row['path'])[row['variable']]
                        labels=row['labels']
                        trace=mat[:,int(labels['signature_column_index'])-1] if mat.ndim==2 else mat[int(labels['measurement_index'])-1,:,int(labels['concentration_group_index'])-1]
                        image=Image.new('RGB',(320,210),'white');draw=ImageDraw.Draw(image)
                        low,high=float(trace.min()),float(trace.max())
                        positions=np.linspace(0,len(trace)-1,300).astype(int)
                        points=[(10+i,185-155*(float(trace[p])-low)/max(high-low,1e-12)) for i,p in enumerate(positions)]
                        draw.line(points,fill='#225dc7',width=1);draw.text((10,190),'Published signature / sample index',fill='black')
                    else:
                        with Image.open(BytesIO(raw) if raw else image_path) as stored:
                            array=np.asarray(stored)
                            if array.ndim==2:
                                values=array.astype(np.float32);low,high=np.percentile(values,(1,99))
                                image=Image.fromarray(np.clip((values-low)*255/max(high-low,1),0,255).astype(np.uint8))
                            else:image=stored.convert('RGB')
                            image.thumbnail((240,240))
                    photo=ImageTk.PhotoImage(image)
                    label=ttk.Label(area,image=photo);label.image=photo;label.pack(side='left',padx=10)
                except (OSError,KeyError,ValueError):pass
            canvas=tk.Canvas(area,width=224,height=224,highlightthickness=0);canvas.pack(side='left')
            self.app.draw_fingerprint(canvas,row['bitstream'],14)
            ttk.Label(window,text='右侧按行读取，即本记录实际用于比较的256位指纹。').pack(pady=5)

    def open_features(self):
        if self.features:os.startfile(self.features['output'])

    def open_experiment(self):
        if not self.features:return
        for name in ('README.md','README.txt'):
            path=Path(self.features['source'])/name
            if path.is_file():os.startfile(path);return
        window=tk.Toplevel(self);window.title('入库时的实验说明');window.geometry('760x550')
        text=tk.Text(window,wrap='word');text.pack(fill='both',expand=True)
        text.insert('1.0',self.features.get('metadata',{}).get('_readme_text') or json.dumps(self.features.get('metadata',{}),ensure_ascii=False,indent=2));text.configure(state='disabled')

    def open_report(self):
        if self.report_path:os.startfile(self.report_path/'report.md')

    def open_plot(self):
        if not self.report_path:return
        from .distribution_viewer import DistributionViewer
        DistributionViewer(self,self.report_path)
