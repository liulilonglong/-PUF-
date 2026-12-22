"""Check structured literature claims against the exact local evidence snapshot.

This is a database-consistency check, not an independent review of a paper's PDF
or of the scientific validity of the model's prose. Unregistered claims stay open.
"""
import json
import math
import re
from decimal import Decimal, InvalidOperation


NUMBER = r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?'
DOI = r'10\.\d{4,9}/[a-zA-Z0-9./_();:-]+'
VALUE_FIELDS = {'mean_value', 'standard_deviation', 'reported_plus_minus', 'min_value', 'max_value',
                'data_count', 'entity_count', 'response_count', 'comparison_count', 'repeated_cycles'}
COUNT_FIELDS = {'data_count', 'entity_count', 'response_count', 'comparison_count', 'repeated_cycles'}


def citation_ids(text):
    return set(x for block in re.findall(r'\[[^\]\n]*\]', text) for x in re.findall(r'\bL\d+\b', block))


def decode_answer(content):
    """A legacy/plain answer is retained verbatim but never called verified."""
    raw = content.strip()
    if raw.startswith('```'):
        raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw, flags=re.I)
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {'answer': content, 'literature_claims': [], 'structured_output': False}
    if not isinstance(data, dict) or not isinstance(data.get('answer'), str) or not data['answer'].strip():
        return {'answer': content, 'literature_claims': [], 'structured_output': False}
    claims = data.get('literature_claims')
    return {'answer': data['answer'], 'literature_claims': claims if isinstance(claims, list) else [],
            'structured_output': isinstance(claims, list)}


def _display_matches(display, value, unit):
    """Allow decimal rounding and explicit fraction -> percent conversion only."""
    if not isinstance(display, str): return False
    match = re.fullmatch(r'\s*(?:约|≈|~|∼)?\s*(' + NUMBER + r')\s*(%|％)?\s*', display)
    if not match: return False
    try:
        shown = Decimal(match[1]); expected = Decimal(str(value))
        if match[2]:
            if unit != 'fraction_0_1': return False
            expected *= 100
        if unit=='count':return shown==expected
        quantum = Decimal(1).scaleb(shown.as_tuple().exponent)
        if unit=='fraction_0_1' and shown!=expected and quantum>(Decimal('.01') if match[2] else Decimal('.001')):
            return False
        return abs(shown - expected) <= quantum / 2 + Decimal('1e-12')
    except (InvalidOperation, ValueError):
        return False


def _number_in_source(value, text, unit):
    if not isinstance(value,(int,float)):return False
    numbers=[float(x) for x in re.findall(NUMBER,text or '')]
    if unit=='fraction_0_1' and re.search(r'%|％|percent',text or '',flags=re.I):
        numbers += [x/100 for x in numbers]
    return any(math.isfinite(x) and abs(x-value)<=1e-12*max(1,abs(value)) for x in numbers)


def _locators(text):
    text=re.sub(DOI,'',text or '',flags=re.I)
    result=set()
    pattern=r'\b(fig(?:ure)?|table|eq|pdf\s*p|p)\.?\s*\(?\s*(\d+)([a-z]?)\)?'
    for kind,number,suffix in re.findall(pattern,text,flags=re.I):
        kind=kind.lower().replace('figure','fig').replace('pdf','').replace(' ','')
        result.add(kind+number+suffix.lower())
    for kind,number,suffix in re.findall(r'(图|表)\s*(\d+)([a-z]?)',text,flags=re.I):
        result.add(('fig' if kind=='图' else 'table')+number+suffix.lower())
    for number in re.findall(r'第?\s*(\d+)\s*页',text):result.add('p'+number)
    return result


def audit_feedback(evidence, result):
    records = {p['citation_id']: p for p in evidence.get('literature', {}).get('records', [])}
    answer = result.get('answer', '')
    cited = citation_ids(answer)
    unknown = sorted(cited - records.keys())
    issues = []; checks = []; seen = set(); source_errors = []
    if unknown: issues.append('回答引用了候选库外编号：' + '、'.join(unknown))
    if not result.get('structured_output'):
        issues.append('回答未提供可核对的结构化引文；不能视为数值已核实。')
    claims = result.get('literature_claims', [])
    if not isinstance(claims, list): claims = []; issues.append('引文清单格式错误。')
    for claim in claims:
        errors = []
        if not isinstance(claim, dict):
            checks.append({'status': 'failed', 'errors': ['引文条目不是对象']}); continue
        cid = claim.get('claim_id', '')
        paper = records.get(claim.get('citation_id')) if isinstance(claim.get('citation_id'),str) else None
        if not re.fullmatch(r'E\d+', str(cid)) or cid in seen: errors.append('引文锚点缺失或重复')
        seen.add(str(cid))
        if not paper: errors.append('论文不在本次候选证据中')
        if '[' + str(cid) + ']' not in answer: errors.append('正文没有对应引文锚点')
        if paper:
            metric = next((m for m in paper.get('metrics', []) if m.get('name') == claim.get('metric')), None)
            field = claim.get('field')
            if claim.get('metric') == 'record' and field in ('bit_length', 'alphabet_size', 'symbol_length'):
                target = paper; unit = 'count'; expected = paper.get(field)
                # Record fields lack metric-level source tokens in the current DB.
                errors.append('记录级数值没有逐项原文证据，需回原文核实')
            elif metric and isinstance(field,str) and field in VALUE_FIELDS:
                target = metric; expected = metric.get(field)
                unit = 'count' if field in COUNT_FIELDS else metric.get('value_unit')
            else:
                target = {}; expected = None; unit = None
                errors.append('指标或字段不存在/不支持核对')
            value = claim.get('value')
            if expected is None: errors.append('数据库此项为缺失值，不允许补成数值')
            elif (isinstance(value, bool) or not isinstance(value, (int, float))
                  or not math.isfinite(value) or abs(value - expected) > 1e-12 * max(1, abs(expected))):
                errors.append('引用原值与数据库字段不一致')
            if claim.get('unit') != unit: errors.append('单位不一致')
            if expected is not None and not _display_matches(claim.get('display_value'), expected, unit):
                errors.append('正文显示值/百分数换算与原值不一致')
            if claim.get('doi') != paper.get('doi'): errors.append('DOI不一致或未提供')
            for key, label in (('source_locator', '页码/图表定位'), ('evidence_token', '原文值片段')):
                if not target.get(key) or claim.get(key) != target.get(key): errors.append(label + '不一致或证据缺失')
            if claim.get('source_page') != target.get('source_page'): errors.append('原文页码不一致')
            token = target.get('evidence_token')
            context = target.get('evidence_context')
            if not context or not token or re.sub(r'\s+', '', str(token)) not in re.sub(r'\s+', '', context):
                errors.append('原文片段不能在已保存上下文中定位，需人工回原文核实')
            if expected is not None and not _number_in_source(expected,context,unit):
                errors.append('字段原值未在所存原文上下文中找到，不能仅凭数据库数值确认原文支持')
            # Require the displayed value, paper ID and claim anchor in the same paragraph.
            paragraphs = [p for p in re.split(r'\n\s*\n', answer) if '[' + str(cid) + ']' in p]
            if not any(claim.get('display_value', '') in p and claim.get('citation_id') in citation_ids(p)
                       for p in paragraphs): errors.append('正文数值、论文编号与引文锚点未对应')
        checks.append({'claim_id': cid, 'citation_id': claim.get('citation_id'),
                       'metric': claim.get('metric'), 'field': claim.get('field'),
                       'display_value': claim.get('display_value'),
                       'status': 'failed' if errors else 'matched', 'errors': errors})
    # A model cannot bypass the registry by simply omitting inconvenient claims.
    # Every numeric citation paragraph must either register its numbers or stay
    # explicitly unresolved. DOI, exact locators, titles and list numbering are
    # bibliographic identifiers rather than measured values.
    literature_section = False
    for paragraph in re.split(r'\n\s*\n', answer):
        headings = re.findall(r'^\s*#{1,6}\s+(.+)$', paragraph, flags=re.M)
        if headings: literature_section = any('文献' in h or '参考' in h for h in headings)
        ids = citation_ids(paragraph)
        if not ids and not literature_section and not re.search(r'文献|论文|作者报告|研究报告',paragraph): continue
        paragraph_dois={m.rstrip('.,;:') for m in re.findall(DOI,paragraph,flags=re.I)}
        expected_dois={str(records[pid].get('doi','')).lower() for pid in ids if pid in records}
        if ids and any(doi.lower() not in expected_dois for doi in paragraph_dois):
            source_errors.append('正文DOI与同段引用论文不一致：'+'、'.join(sorted(paragraph_dois)))
        if ids and not paragraph_dois:issues.append('引文段落未标明DOI：'+'、'.join(sorted(ids)))
        allowed_locators=set()
        for pid in ids:
            for metric in records.get(pid,{}).get('metrics',[]):
                allowed_locators.update(_locators(metric.get('source_locator','')))
                if metric.get('source_page') is not None:allowed_locators.add('p'+str(metric['source_page']))
        body_locators=_locators(paragraph)
        if ids and body_locators-allowed_locators:
            source_errors.append('正文页码/图表与引用记录不符：'+'、'.join(sorted(body_locators-allowed_locators)))
        remaining = re.sub(r'^\s*\d+[.、)]\s*', '', paragraph, flags=re.M)
        remaining = re.sub(r'\[(?:L|E)\d+[^\]\n]*\]', '', remaining)
        remaining = re.sub(r'(?:https?://(?:dx\.)?doi\.org/|DOI\s*[:：]?\s*)?'+DOI, '', remaining, flags=re.I)
        for pid in ids:
            paper = records.get(pid, {})
            if paper.get('title'): remaining = remaining.replace(paper['title'], '')
            for m in paper.get('metrics', []):
                if m.get('source_locator'): remaining = remaining.replace(m['source_locator'], '')
            for claim in claims:
                if isinstance(claim, dict) and claim.get('citation_id') == pid and '[' + str(claim.get('claim_id')) + ']' in paragraph:
                    if isinstance(claim.get('display_value'), str): remaining = remaining.replace(claim['display_value'], '')
        remaining = re.sub(r'(?:Fig\.?|Table|Eq\.?|PDF\s*p\.?|p\.|第)\s*\d+[a-zA-Z]?(?:页|图|表)?', '', remaining, flags=re.I)
        if re.search(NUMBER, remaining):
            issues.append('存在未登记或未定位的文献数值，需复核：' + paragraph.strip()[:160])
    failed = sum(c['status'] == 'failed' for c in checks)
    matched = sum(c['status'] == 'matched' for c in checks)
    issues.extend(source_errors)
    status = 'failed' if failed or unknown or source_errors else ('needs_review' if issues else 'passed')
    label = {'failed': '有问题：引用的数字或出处对不上', 'needs_review': '基本对得上，但还有几处要确认', 'passed': '引用的数字和出处都对得上'}[status]
    if status=='passed' and not claims:label='这次没引用文献数字，不用核对'
    return {'version': 'local-citation-audit-1', 'status': status, 'summary': label,
            'cited_papers': len(cited), 'matched_claims': matched, 'failed_claims': failed,
            'unknown_citation_ids': unknown, 'claims': checks, 'issues': issues,
            'scope': '只核对了本地存的原值、单位和出处，没有回论文全文重查，也不代表结论一定成立。'}


_METRIC_NAMES={'intra_hd':'组内距离','inter_hd':'组间距离','uniformity':'0/1 均匀性','enib':'有效独立位数','record':'记录级字段'}

_ERROR_WORDS=(
    ('引文锚点缺失或重复','引文编号缺失或重复'),
    ('论文不在本次候选证据中','这篇论文不在这次候选里'),
    ('正文没有对应引文锚点','正文里没有对应的[E编号]'),
    ('指标或字段不存在/不支持核对','这个指标或字段没法核对'),
    ('数据库此项为缺失值，不允许补成数值','库里这一项是空的，不能补数字'),
    ('引用原值与数据库字段不一致','引用的数和库里对不上'),
    ('正文显示值/百分数换算与原值不一致','正文写的数和原值对不上'),
    ('DOI不一致或未提供','DOI 对不上或没写'),
    ('页码/图表定位不一致或证据缺失','页码或图表位置对不上'),
    ('原文值片段不一致或证据缺失','原文原话对不上'),
    ('原文页码不一致','原文页码不一致'),
    ('原文片段不能在已保存上下文中定位，需人工回原文核实','原文原话在已存内容里找不到，要回原文核实'),
    ('字段原值未在所存原文上下文中找到，不能仅凭数据库数值确认原文支持','库里这个数在原文里找不到，不能算已核实'),
    ('正文数值、论文编号与引文锚点未对应','正文的数字、论文编号、引文编号不在同一段'),
    ('记录级数值没有逐项原文证据，需回原文核实','记录级数字没有逐项原文证据，要回原文核实'),
    ('引文清单格式错误','引文清单格式不对'),
    ('回答未提供可核对的结构化引文；不能视为数值已核实','回答里没有可核对的引文清单，数字不能算已核实'),
    ('回答引用了候选库外编号','回答引用了候选库外的编号'),
)


def _plain_error(text):
    for old,new in _ERROR_WORDS:
        if text.startswith(old):return new+text[len(old):]
    return text


def audit_text(audit):
    total=audit['matched_claims']+audit['failed_claims']
    lines=[audit['summary'],f"这次引用 {audit['cited_papers']} 篇论文，核对了 {total} 个数字：对得上 {audit['matched_claims']} 个，有问题 {audit['failed_claims']} 个。"]
    for c in audit['claims']:
        name=_METRIC_NAMES.get(c.get('metric'),c.get('metric') or '')
        head=f"- [{c.get('claim_id','?')}] {c.get('citation_id','?')} 的{name}（{c.get('display_value','')}）："
        lines.append(head+('数字、单位、出处都对得上' if c['status']=='matched' else '；'.join(_plain_error(e) for e in c['errors'])))
    lines.extend('- '+_plain_error(x) for x in audit['issues'])
    lines.append(audit['scope'])
    return '\n\n'.join(lines)
