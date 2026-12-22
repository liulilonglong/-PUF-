"""Select immutable extraction batches from a fingerprint database."""
from pathlib import Path
import json
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from .fingerprint_store import DEFAULT_DB,list_runs,load_runs


class FingerprintLibraryDialog(tk.Toplevel):
    def __init__(self,master,on_load,db_path=DEFAULT_DB):
        super().__init__(master)
        self.title('打开已入库指纹');self.geometry('860x530');self.transient(master.winfo_toplevel());self.grab_set()
        self.on_load=on_load;self.path=tk.StringVar(value=str(db_path));self.dataset=tk.StringVar();self.runs=[];self.datasets={}
        area=ttk.Frame(self,padding=16);area.pack(fill='both',expand=True)
        top=ttk.Frame(area);top.pack(fill='x')
        ttk.Entry(top,textvariable=self.path,state='readonly').pack(side='left',fill='x',expand=True)
        ttk.Button(top,text='选择其他指纹库…',command=self.browse).pack(side='left',padx=(8,0))
        ttk.Label(area,text='选择数据集，再选择一批或多批指纹；按住Ctrl可多选，相同指纹自动去重。').pack(anchor='w',pady=10)
        self.choice=ttk.Combobox(area,textvariable=self.dataset,state='readonly');self.choice.pack(fill='x')
        self.choice.bind('<<ComboboxSelected>>',lambda e:self.render())
        body=ttk.Frame(area);body.pack(fill='both',expand=True,pady=10)
        self.table=ttk.Treeview(body,columns=('time','name','settings','count','origin'),show='headings',selectmode='extended')
        for key,title,width in [('time','入库时间',175),('name','配置名称',140),('settings','处理参数',280),('count','记录数',65),('origin','溯源信息',140)]:
            self.table.heading(key,text=title);self.table.column(key,width=width)
        scroll=ttk.Scrollbar(body,orient='vertical',command=self.table.yview);self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(side='left',fill='both',expand=True);scroll.pack(side='right',fill='y')
        self.status=tk.StringVar();ttk.Label(area,textvariable=self.status,wraplength=810).pack(fill='x')
        self.load_button=ttk.Button(area,text='加载所选指纹（无需重新提取）',command=self.load);self.load_button.pack(anchor='e',pady=(10,0))
        self.refresh()

    def browse(self):
        selected=filedialog.askopenfilename(parent=self,title='选择指纹数据库',filetypes=[('SQLite数据库','*.db')])
        if selected:self.path.set(selected);self.refresh()

    def refresh(self):
        self.runs=[];self.datasets={}
        try:
            if Path(self.path.get()).is_file():self.runs=list_runs(self.path.get())
            for run in self.runs:
                self.datasets[f"{run['kind']} | {Path(run['root']).name} | {run['dataset_id'][:8]}"]=run['dataset_id']
            self.choice.configure(values=list(self.datasets))
            self.dataset.set(next(iter(self.datasets),''));self.render()
            self.status.set('从数据库读取你此前导入并提取的指纹及标签。' if self.runs else '指纹库为空。请关闭本窗口，先在主界面导入源数据，再点击“1 提取并入库”。')
        except Exception as exc:
            self.table.delete(*self.table.get_children());self.load_button.configure(state='disabled');self.status.set(str(exc))

    def render(self):
        self.table.delete(*self.table.get_children())
        for run in self.runs:
            if run['dataset_id']==self.datasets.get(self.dataset.get()):
                settings=json.loads(run['metadata_json']).get('_processing_options',{})
                setting_key,caption={'mim':('mim_threshold_offset','Otsu阈值偏移'),
                    'famos':('dct_threshold','DCT判位阈值'),'custom':('dct_threshold','DCT判位阈值'),
                    'zenodo_hyper':('hyper_seed','抽样种子'),
                    'zenodo_fiber':('fiber_difference_threshold','相邻区块均值差阈值')}.get(run['kind'],('','参数'))
                text=f'{caption} {settings[setting_key]}' if setting_key in settings else '旧结果未提供完整参数'
                self.table.insert('','end',iid=run['run_id'],values=(run['created_at'][:19].replace('T',' '),run['name'],text,run['records'],
                    '完整处理参数' if run['provenance']=='native' else '旧结果：部分信息未知'))
        rows=self.table.get_children()
        if rows:self.table.selection_set(rows[0])
        self.load_button.configure(state='normal' if rows else 'disabled')

    def load(self):
        try:value=load_runs(self.path.get(),list(self.table.selection()))
        except Exception as exc:messagebox.showerror('无法加载指纹',str(exc),parent=self);return
        self.destroy();self.on_load(value)
