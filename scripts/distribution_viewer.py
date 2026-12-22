"""Interactive views of saved distributions; never recompute or modify metrics."""
import csv
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import numpy as np
from matplotlib import rc_context
from matplotlib.figure import Figure
from matplotlib.ticker import PercentFormatter
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg,NavigationToolbar2Tk
from PIL import Image
from .metric_plots import RESAMPLING_NOTE


def read_rows(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as handle:return list(csv.DictReader(handle))


def hd_series(rows,proportion):
    x=np.array([float(r['normalized_hd']) for r in rows])
    counts=[np.array([int(r[k]) for r in rows],dtype=np.int64) for k in ('within_pairs','between_pairs')]
    totals=[int(v.sum()) for v in counts]
    y=[v/total if proportion and total else v.astype(float) for v,total in zip(counts,totals)]
    return x,y,totals


def build_figure(output,kind,proportion=True,show_within=True,show_between=True):
    with rc_context({'font.family':['Microsoft YaHei','SimHei','DejaVu Sans'],'axes.unicode_minus':False}):
        return _build_figure(output,kind,proportion,show_within,show_between)


def _build_figure(output,kind,proportion,show_within,show_between):
    output=Path(output);figure=Figure(figsize=(9,4.5),dpi=100,constrained_layout=True);ax=figure.add_subplot()
    summary_path=output/'summary.json'
    summary=json.loads(summary_path.read_text(encoding='utf-8')) if summary_path.exists() else {}
    png={'hd':'distance_distribution.png','uniformity':'uniformity_distribution.png','enib':'enib_distribution.png'}[kind]
    if kind=='hd' and (output/'distance_histogram.csv').is_file():
        x,ys,totals=hd_series(read_rows(output/'distance_histogram.csv'),proportion)
        for label,color,y,n,visible in zip(('标签组内','标签组间'),('#225dc7','#dd8435'),ys,totals,(show_within,show_between)):
            if visible:ax.plot(x,y,color=color,label=f'{label}（{n:,} 对）')
        ax.set(xlabel='归一化汉明距离',ylabel='各组配对占比' if proportion else '配对数',
               title='HD分布：各组分别归一化' if proportion else 'HD分布：实际配对数',xlim=(0,1))
        ax.set_ylim(bottom=0)
        if proportion:ax.yaxis.set_major_formatter(PercentFormatter(1))
        if show_within or show_between:ax.legend()
        else:ax.text(.5,.5,'请选择组内或组间曲线',ha='center',transform=ax.transAxes)
    elif kind=='uniformity' and (output/'uniformity_histogram.csv').is_file():
        rows=read_rows(output/'uniformity_histogram.csv')
        x=np.array([float(r['ones_fraction']) for r in rows]);counts=[int(r['records']) for r in rows]
        ax.bar(x,counts,width=.85/max(len(x)-1,1),color='#225dc7')
        ax.axvline(.5,color='#607086',linestyle='--',label='50%参考位置')
        ax.set(xlim=(-.02,1.02),xlabel='每条指纹中1的比例',ylabel='记录数',title='比特均匀性分布（逐响应）')
        ax.xaxis.set_major_formatter(PercentFormatter(1));ax.legend()
    elif kind=='enib' and (output/'enib_resampling.csv').is_file() and (rows:=read_rows(output/'enib_resampling.csv')):
        values=[float(r['raw_ENIB_model']) for r in rows if r['raw_ENIB_model'] not in ('','None')]
        if values:
            edges=np.histogram_bin_edges(values,bins=35)
            groups=[[float(r['raw_ENIB_model']) for r in rows if r['raw_ENIB_model'] not in ('','None') and r['status']==status]
                    for status in ('模型范围内','超出1到码长范围')]
            ax.hist(groups,bins=edges,stacked=True,color=['#225dc7','#dd8435'],label=['模型范围内','超出1到码长范围'])
            estimate=summary.get('ENIB_model',{}).get('value')
            if estimate is not None:ax.axvline(estimate,color='#23865b',linestyle='--',label='本次原始模型估计')
            ax.set(xlabel='ENIB原始方差模型比值（未裁剪）',ylabel='重采样次数',title='ENIB模型重采样分布');ax.legend()
        else:ax.text(.5,.5,'当前没有有效ENIB模型重采样值',ha='center',transform=ax.transAxes)
    elif (output/png).is_file():
        # Historical reports may only have PNGs. Toolbar still permits image zoom.
        with Image.open(output/png) as image:ax.imshow(np.asarray(image).copy())
        ax.set_axis_off();ax.set_title('旧结果：图片缩放视图')
    else:
        ax.set_axis_off();ax.text(.5,.5,'此结果未保存对应分布数据或图片',ha='center',transform=ax.transAxes)
    return figure


class ChineseToolbar(NavigationToolbar2Tk):
    toolitems=(('恢复全图','恢复原始视图','home','home'),
               ('上一步','返回上一视图','back','back'),('下一步','前往下一视图','forward','forward'),
               (None,None,None,None),('拖动','点击后按住鼠标拖动图像','move','pan'),
               ('框选放大','点击后拖出矩形，放大选中区域','zoom_to_rect','zoom'),
               (None,None,None,None),('保存图片','另存当前视图','filesave','save_figure'))

    def _update_buttons_checked(self):
        for text,mode in [('拖动','pan/zoom'),('框选放大','zoom rect')]:
            if text in self._buttons:
                if self.mode==mode:self._buttons[text].select()
                else:self._buttons[text].deselect()


class InteractiveChart(ttk.Frame):
    def __init__(self,master,output,kind):
        super().__init__(master,padding=8)
        self.output=Path(output);self.kind=kind;self.canvas=None;self.toolbar=None;self.scroll_id=None
        self.proportion=tk.StringVar(value='各组占比（分别归一化）')
        self.within=tk.BooleanVar(value=True);self.between=tk.BooleanVar(value=True)
        if kind=='hd':
            controls=ttk.Frame(self);controls.pack(fill='x',pady=(0,6))
            ttk.Label(controls,text='纵轴显示').pack(side='left')
            choice=ttk.Combobox(controls,textvariable=self.proportion,values=('各组占比（分别归一化）','实际配对数'),state='readonly',width=25)
            choice.pack(side='left',padx=8);choice.bind('<<ComboboxSelected>>',lambda event:self.redraw())
            ttk.Checkbutton(controls,text='组内',variable=self.within,command=self.redraw).pack(side='left',padx=6)
            ttk.Checkbutton(controls,text='组间',variable=self.between,command=self.redraw).pack(side='left',padx=6)
        self.plot=ttk.Frame(self);self.plot.pack(fill='both',expand=True)
        self.nav=ttk.Frame(self);self.nav.pack(fill='x')
        note={'hd':'占比模式下，每条曲线的配对占比合计为100%；切换显示不改变指标。可取消“组间”单独查看组内。',
              'uniformity':'每条指纹贡献一个1的比例；MIM固定50%来自编码规则，不是独立随机性证据。',
              'enib':RESAMPLING_NOTE}[kind]
        self.note=ttk.Label(self,text=note,wraplength=880);self.note.pack(fill='x',pady=(6,0))
        self.bind('<Configure>',lambda event:self.note.configure(wraplength=max(200,event.width-30)))
        self.bind('<Destroy>',self.dispose)
        self.redraw()

    def redraw(self):
        self.dispose()
        try:self.figure=build_figure(self.output,self.kind,self.proportion.get().startswith('各组占比'),self.within.get(),self.between.get())
        except (OSError,ValueError,KeyError) as exc:
            self.figure=Figure(figsize=(9,4.5));ax=self.figure.add_subplot();ax.axis('off')
            ax.text(.03,.5,'分布文件无法读取，请核查结果目录：'+str(exc),wrap=True,transform=ax.transAxes)
        self.canvas=FigureCanvasTkAgg(self.figure,master=self.plot)
        self.canvas.get_tk_widget().pack(fill='both',expand=True)
        self.toolbar=ChineseToolbar(self.canvas,self.nav,pack_toolbar=False);self.toolbar.pack(fill='x')
        self.canvas.draw();self.toolbar.update();self.toolbar.push_current()
        self.scroll_id=self.canvas.mpl_connect('scroll_event',self.wheel)

    def wheel(self,event):
        if event.inaxes is None or event.xdata is None or event.ydata is None:return
        ax=event.inaxes;scale=1/1.3 if event.button=='up' else 1.3
        for point,getter,setter in [(event.xdata,ax.get_xlim,ax.set_xlim),(event.ydata,ax.get_ylim,ax.set_ylim)]:
            low,high=getter();setter(point+(low-point)*scale,point+(high-point)*scale)
        self.toolbar.push_current();self.canvas.draw_idle()

    def dispose(self,event=None):
        if event is not None and event.widget is not self:return
        if self.canvas:
            if self.scroll_id is not None:self.canvas.mpl_disconnect(self.scroll_id)
            widget=self.canvas.get_tk_widget()
            for attr in ('_idle_draw_id','_event_loop_id'):
                token=getattr(self.canvas,attr,None)
                if token:widget.after_cancel(token);setattr(self.canvas,attr,None)
            if self.toolbar:self.toolbar.destroy()
            widget.destroy();self.figure.clear();self.canvas=None


class DistributionViewer(tk.Toplevel):
    def __init__(self,parent,output):
        super().__init__(parent);self.title('本次方案的指标分布图')
        width=min(1100,self.winfo_screenwidth()-80);height=min(760,self.winfo_screenheight()-100)
        self.geometry(f'{width}x{height}');self.minsize(760,500)
        ttk.Label(self,text='滚轮：以鼠标位置缩放　｜　框选放大：拖出矩形　｜　拖动：移动视图　｜　恢复全图：还原').pack(fill='x',padx=16,pady=(10,4))
        tabs=ttk.Notebook(self);tabs.pack(fill='both',expand=True,padx=10,pady=8)
        paths={}
        for title,kind,name in [('HD 分布','hd','distance_distribution.png'),('比特均匀性','uniformity','uniformity_distribution.png'),('ENIB 模型重采样','enib','enib_distribution.png')]:
            chart=InteractiveChart(tabs,output,kind);tabs.add(chart,text=title);paths[str(chart)]=Path(output)/name
        def open_original():
            path=paths[tabs.select()]
            if path.is_file():os.startfile(path)
        ttk.Button(self,text='打开原报告图片',command=open_original).pack(pady=(0,8))
