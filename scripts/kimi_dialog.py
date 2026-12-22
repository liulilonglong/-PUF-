"""Small optional Kimi UI; requests run off the Tk thread."""
import json
import os
import queue
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk,messagebox
from . import kimi_advisor as advisor
from .feedback_view import focus_text,metric_overview,references_text,render_markdown
from .citation_audit import audit_feedback,audit_text


class KimiUI:
    def __init__(self,panel,toolbar,actions):
        self.panel=panel;self.analysis_id=None;self.database=None;self.output=None
        try:self.config=advisor.load_config()
        except ValueError:self.config={**advisor.DEFAULTS,'api_key':''}
        settings=ttk.Button(toolbar,text='AI设置…',command=self.settings)
        settings.pack(side='right');panel.library_buttons.append(settings)
        self.button=ttk.Button(actions,text='AI反馈…',command=self.open_feedback,state='disabled')
        self.button.pack(side='right',padx=8)

    def invalidate(self):
        self.analysis_id=None;self.button.configure(state='disabled')

    def set_result(self,summary,output):
        self.analysis_id=summary.get('analysis_id');self.database=summary.get('fingerprint_database');self.output=output
        self.button.configure(state='normal' if self.analysis_id and self.database else 'disabled')

    def settings(self):
        window=tk.Toplevel(self.panel);window.title('Kimi AI设置');window.geometry('680x345')
        window.transient(self.panel.app);window.grab_set()
        ttk.Label(window,text='Kimi开放平台API；Key仅保留在本次会话，不写入项目或报告。',wraplength=640).grid(row=0,column=0,columnspan=2,padx=16,pady=14)
        variables={}
        for i,(key,title) in enumerate([('api_key','API Key'),('base_url','服务地址'),('model','模型名称')],1):
            ttk.Label(window,text=title).grid(row=i,column=0,padx=16,pady=9,sticky='w')
            variable=tk.StringVar(value=self.config.get(key,''));variables[key]=variable
            ttk.Entry(window,textvariable=variable,width=52,show='*' if key=='api_key' else '').grid(row=i,column=1,padx=16,pady=9)
        ttk.Label(window,text='地址/模型记住到用户目录；也支持MOONSHOT_API_KEY环境变量。\n国内地址：https://api.moonshot.cn/v1。K3 系列都强制思考、关不掉；想快就用 kimi-k3.1-pro-highspeed（约2～3倍），程序已把推理强度设为 low。',wraplength=640).grid(row=4,column=0,columnspan=2,padx=16,pady=10,sticky='w')
        def save():
            try:self.config=advisor.save_config({k:v.get() for k,v in variables.items()})
            except (ValueError,OSError) as exc:messagebox.showerror('设置未保存',str(exc),parent=window);return
            window.destroy()
        ttk.Button(window,text='保存设置',command=save).grid(row=5,column=1,pady=8,sticky='e',padx=16)

    def open_feedback(self):
        if not self.analysis_id or self.panel.app.running:return
        window=tk.Toplevel(self.panel);window.title('Kimi实验分析与建议');window.transient(self.panel.app)
        window.geometry(f'{min(1000,window.winfo_screenwidth()-80)}x{min(760,window.winfo_screenheight()-100)}')
        window.minsize(760,560)
        analysis_id=self.analysis_id;database=self.database;output=Path(self.output)
        tasks=queue.Queue();cancel=threading.Event();last={}
        window.bind('<Destroy>',lambda event:cancel.set() if event.widget is window else None)
        ttk.Label(window,text=f'分析ID：{analysis_id}',wraplength=860).pack(anchor='w',padx=16,pady=(12,4))
        ttk.Label(window,text='发送本次指标、条件摘要、实验说明及论文证据给Kimi；不发送原图、完整指纹或API Key到报告。',wraplength=860).pack(fill='x',padx=16)
        overview=tk.StringVar(value=metric_overview(None))
        overview_label=ttk.Label(window,textvariable=overview,wraplength=860,font=('Microsoft YaHei UI',10,'bold'))
        overview_label.pack(fill='x',padx=16,pady=(8,2))
        window.bind('<Configure>',lambda event:overview_label.configure(wraplength=max(300,event.width-35)) if event.widget is window else None)
        tabs=ttk.Notebook(window);tabs.pack(fill='both',expand=True,padx=16,pady=8)
        texts={}
        for title in ('重点结论','完整分析','文献依据','引用核对'):
            area=ttk.Frame(tabs);tabs.add(area,text=title)
            text=tk.Text(area,wrap='word',font=('Microsoft YaHei UI',11),padx=16,pady=12)
            text.pack(side='left',fill='both',expand=True)
            scroll=ttk.Scrollbar(area,command=text.yview);scroll.pack(side='right',fill='y');text.configure(yscrollcommand=scroll.set)
            texts[title]=text
        render_markdown(texts['重点结论'],'点击“生成反馈”，依次查看：本次数字说明什么、从标签推测的实验过程、具体怎样改进。论文出处与引用核对分开展示。')
        question=tk.StringVar();row=ttk.Frame(window);row.pack(fill='x',padx=16,pady=4)
        ttk.Label(row,text='补充问题（可留空）').pack(side='left')
        entry=ttk.Entry(row,textvariable=question);entry.pack(side='left',fill='x',expand=True,padx=(8,0))
        status=tk.StringVar(value='尚未发送请求。');ttk.Label(window,textvariable=status,wraplength=860).pack(fill='x',padx=16,pady=4)
        row=ttk.Frame(window);row.pack(fill='x',padx=16,pady=(4,12))
        def show(content):
            render_markdown(texts['重点结论'],content)
        def show_result(result,evidence=None):
            evidence=evidence or last.get('evidence')
            audit=audit_feedback(evidence or {},result)
            overview.set(metric_overview(evidence))
            show('**'+audit['summary']+'**\n'+('存在待复核项，请先查看“引用核对”。\n\n' if audit['status']!='passed' else '\n')+focus_text(result['answer']))
            render_markdown(texts['完整分析'],result['answer'])
            render_markdown(texts['文献依据'],references_text(result['answer'],evidence))
            render_markdown(texts['引用核对'],audit_text(audit))
            tabs.select(0)
        def start():
            if not self.config.get('api_key'):
                self.settings();return
            config=dict(self.config)
            generate.configure(state='disabled');open_files.configure(state='disabled');entry.configure(state='disabled')
            prompt=question.get();status.set('正在读取指标、实验与算法标签、分组配对规则及论文证据，等待Kimi回复…')
            show('正在整理本次实验信息，请Kimi解释结果、推测实验过程并提出具体建议…')
            for name in ('完整分析','文献依据','引用核对'):render_markdown(texts[name],'正在生成…')
            def worker():
                try:
                    evidence=advisor.build_evidence(database,analysis_id,question=prompt)
                    tasks.put(('evidence',evidence))
                    result=advisor.request_feedback(evidence,config,cancel)
                    if cancel.is_set():return
                    try:folder=advisor.save_feedback(output,evidence,result,config)
                    except OSError:
                        tasks.put(('unsaved',result));return
                    tasks.put(('done',(result,folder)))
                except Exception as exc:tasks.put(('error',str(exc)))
            threading.Thread(target=worker,daemon=True).start()
        def poll():
            if cancel.is_set():return
            try:
                event,value=tasks.get_nowait()
                if event=='evidence':
                    last['evidence']=value;overview.set(metric_overview(value))
                    window.after(100,poll);return
                generate.configure(state='normal');entry.configure(state='normal')
                if event=='unsaved':
                    show_result(value);status.set('已收到回答，但文件保存失败；可从文本区复制，检查结果目录的写入权限。')
                elif event=='done':
                    result,folder=value;last['folder']=folder;show_result(result)
                    record=json.loads((folder/'response.json').read_text(encoding='utf-8'))
                    warning='；回答达到长度上限' if result.get('truncated') else ''
                    if record['unknown_citation_ids']:warning+='；出现库外引用编号，请复核'
                    if record.get('citation_audit',{}).get('status')!='passed':warning+='；引用存在待复核项'
                    status.set('反馈和完整证据已保存'+warning+'。');open_files.configure(state='normal')
                else:status.set('请求未完成，可修正设置后重新打开反馈。');show(value)
            except queue.Empty:pass
            window.after(100,poll)
        generate=ttk.Button(row,text='生成反馈',command=start);generate.pack(side='left')
        open_files=ttk.Button(row,text='打开反馈与证据',state='disabled',command=lambda:os.startfile(last['folder']));open_files.pack(side='left',padx=8)
        ttk.Button(row,text='关闭',command=window.destroy).pack(side='right')
        # Reopen the latest response for exactly this analysis without making a
        # paid request; older verbose responses get an explicitly labelled excerpt.
        saved=[]
        for path in (output/'ai_feedback').glob('*/response.json'):
            try:
                record=json.loads(path.read_text(encoding='utf-8'))
                if record.get('analysis_id')==analysis_id:saved.append((record.get('created_at',''),path,record))
            except (OSError,ValueError):continue
        if saved:
            _,path,record=max(saved,key=lambda item:item[0])
            try:
                evidence=json.loads((path.parent/'evidence.json').read_text(encoding='utf-8'))
                last.update(folder=path.parent,evidence=evidence);show_result(record,evidence)
                open_files.configure(state='normal')
                if record.get('feedback_format')!=advisor.FEEDBACK_FORMAT:
                    status.set('已载入旧版反馈，未发送新请求。点击“生成反馈”才会按“结果说明—实验过程推测—具体建议”重新分析。')
                else:
                    status.set('已载入已保存反馈，未发送新请求。可阅读实验推测、改进建议及文献依据。')
            except (OSError,ValueError,KeyError):pass
        window.after(100,poll)
