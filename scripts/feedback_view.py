"""Readable feedback projections; retain the exact model answer in full view."""
import re
from .citation_audit import citation_ids


def sections(answer):
    result=[];title='';lines=[]
    for line in answer.splitlines():
        match=re.match(r'^\s*#{1,6}\s+(.+)',line)
        if match:
            if title or any(s.strip() for s in lines):result.append((title,'\n'.join(lines).strip()))
            title=match[1].strip();lines=[]
        else:lines.append(line)
    if title or any(s.strip() for s in lines):result.append((title,'\n'.join(lines).strip()))
    return result


def focus_text(answer):
    parts=sections(answer)
    if any('本次结果说明' in title for title,_ in parts):
        return '\n\n'.join('## '+title+'\n'+body for title,body in parts
            if any(key in title for key in ('本次结果说明','实验过程推测','实验改进建议')))
    if any('一句话结论' in title or '关键发现' in title for title,_ in parts):
        return '\n\n'.join('## '+title+'\n'+body for title,body in parts
            if any(key in title for key in ('一句话结论','关键发现','下一步')))
    # Older long responses remain unchanged in full view. Show clearly labelled
    # paragraph excerpts, without inventing a new AI verdict or rounding citations.
    chosen=[]
    for title,body in parts:
        if any(key in title for key in ('文献','参考','解释边界','注意')):continue
        paragraphs=[p.strip() for p in body.split('\n\n') if p.strip()]
        if paragraphs:
            paragraph=paragraphs[0]
            if len(paragraph)>420:
                paragraph=paragraph[:420]+'……（本段节选，详见完整分析）'
            chosen.append('## '+(title or '结论摘录')+'\n'+paragraph)
    return '旧版回答的段落摘录，完整论证保留在“完整分析”；重新生成可获得新版实验分析与建议。\n\n'+'\n\n'.join(chosen)


def metric_overview(evidence):
    if not evidence:return '关键数字在读取本次证据后显示。'
    s=evidence.get('analysis',{})
    def percent(key,field='mean'):
        value=(s.get(key) or {}).get(field)
        return f'{value:.2%}' if isinstance(value,(int,float)) else '未估计'
    enib=s.get('ENIB_model',{}).get('value')
    model=f'{enib:.2f}' if isinstance(enib,(int,float)) else '未估计'
    text=(f"组内HD {percent('within_hd')}　组间HD {percent('between_hd')}（不同位的比例）\n"
        f"指纹中1的比例 {percent('uniformity')}　ENIB {model}（距离方差模型估计，非安全位数）")
    if s.get('label_far') or s.get('label_frr'):
        text+=f"\n标签误接受率 {percent('label_far','rate')}　标签误拒绝率 {percent('label_frr','rate')}"
    return text


def references_text(answer,evidence):
    names={'intra_hd':'组内距离','inter_hd':'组间距离','uniformity':'指纹中1的比例','enib':'ENIB（等效独立位数模型）'}
    passages=['## '+title+'\n'+body for title,body in sections(answer) if any(k in title for k in ('文献','参考'))]
    cited=citation_ids(answer)
    papers=(evidence or {}).get('literature',{}).get('records',[])
    literature=(evidence or {}).get('literature',{})
    if literature.get('retrieval'):
        catalog=literature.get('catalog',{})
        passages.insert(0,f"## 这次怎么挑的论文\n库里共有 {catalog.get('papers_total',0)} 篇，这次挑出 {len(papers)} 篇候选，正文实际引用 {len(cited)} 篇。\n"
            +literature['retrieval'].get('strategy',''))
        if literature['retrieval'].get('fallback'):
            passages.append('没找到和这次实验主题对得上的论文，下面这些只能当方法参考。')
    matched=[p for p in papers if p['citation_id'] in cited]
    if matched:
        passages.append('## 正文引用到的论文')
        for p in matched:
            passages.append(f"**[{p['citation_id']}] {p['title']}**\nDOI：{p['doi']}\n论文应用场景：{p.get('application','未提供')}\n实验条件：{p.get('condition','未提供')}")
            match=p.get('match',{})
            if match:
                passages.append('为什么选它：'+'；'.join(match.get('reasons',[]))+'\n能不能直接比：'+match.get('compatibility',{}).get('status','还没核实'))
            for metric in p.get('metrics',[]):
                name=names.get(metric.get('name'),metric.get('name') or '')
                lines=[f"{name}："+(str(metric['mean_value']) if metric.get('mean_value') is not None else '库里没这个数')]
                for key,title in (('null_reason','为什么没有'),('count_note','样本怎么算的'),('extraction_method','数据怎么来的'),
                                  ('source_locator','原文位置'),('evidence_token','原文原话'),('notes','要注意')):
                    if metric.get(key):lines.append(title+'：'+str(metric[key]))
                passages.append('\n'.join(lines))
            for alternative in p.get('alternative_reports',[]):
                passages.append('别的报告：'+str(alternative.get('value'))+'；'+str(alternative.get('source_locator',''))+'；'+str(alternative.get('explanation','')))
    if papers and not matched:
        passages.append('## 候选论文（正文没引用）\n'+'\n'.join(
            f"- [{p['citation_id']}] {p['title']}：为什么在候选里——"+'；'.join(p.get('match',{}).get('reasons',[])) for p in papers))
    if not passages:return '这次回答没有单列文献依据。想看候选论文和证据，点“打开反馈与证据”。'
    return '\n\n'.join(passages)


def render_markdown(widget,content):
    widget.configure(state='normal');widget.delete('1.0','end')
    widget.tag_configure('heading',font=('Microsoft YaHei UI',13,'bold'),foreground='#17233b',spacing1=12,spacing3=7)
    widget.tag_configure('bold',font=('Microsoft YaHei UI',11,'bold'),foreground='#17233b')
    widget.tag_configure('body',spacing1=2,spacing3=6)
    for line in content.splitlines():
        heading=re.match(r'^\s*#{1,6}\s+(.*)',line)
        if heading:
            widget.insert('end',heading[1].replace('**','')+'\n','heading');continue
        line=re.sub(r'^\s*[-*]\s+','• ',line)
        for i,chunk in enumerate(re.split(r'\*\*(.*?)\*\*',line)):
            widget.insert('end',chunk,'bold' if i%2 else 'body')
        widget.insert('end','\n')
    widget.configure(state='disabled');widget.yview_moveto(0)
