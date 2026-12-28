#!/usr/bin/env python3
"""
抖闻工坊 · Horizon 架构实时新闻采集与合规校核脚本
1. 并发拉取结构化 RSS/Atom，强制保留原始发布时间（按 --hours 过滤）
2. 强化同题去重（同义词归一化 + 核心主题合并，优先保留含具体数据的标题，杜绝 GDP/长三角指数重复上榜）
3. 自动合规防误导标注：
   - 立法草案/一审/二审/征求意见稿：自动标注「草案，尚未生效」
   - 央行逆回购/MLF：自动提取净投放/净回笼，并明确区分「操作额」与「实际净投放」
4. 同步输出 data/latest_news.json、data/latest_news.js、data/latest_digest.md
"""
import argparse
import datetime
import email.utils
import html
import json
import os
import re
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

ROUNDUP_RE = re.compile(r'晚报|综述|新闻早报|盘前必读|日报速递|早间播报|龙虎榜|主力资金|涨停复盘|盘点|直播|早知道|早报|早新闻|午评|收评|开盘|停牌提示|编辑部|县|乡|镇|村|区：|暖高原|幸福账单|司法为民|拓展发展空间|持续升温|增开多趟|第一观察|学习贯彻|主题教育|调研座谈|召开会议|表彰|慰问|志愿服务|文艺汇演|书画展|数说.*这十年')
HIGH_VALUE_RE = re.compile(r'1月1日起|新规|正式实施|涨价|降价|免费|补贴|医保|社保|退休|延迟|个税|房贷|降息|降准|央行|证监会|A股|黄金|暴涨|暴跌|新高|新低|首次|突破|史上|万亿|曝光|通报|处罚|召回|辟谣|高铁|一站直达|车船税|国标|AI|芯片|关税')
DRAFT_LAW_RE = re.compile(r'(草案|征求意见稿|一审|二审|三审|提请审议)')
REPO_OP_RE = re.compile(r'(逆回购|MLF|中期借贷便利)')
MEDIA_SUFFIX_RE = re.compile(r'\s*[-—–|｜]\s*[^-—–|｜]{2,18}$')
UA = 'DouwenHorizonCollector/1.2 (+https://github.com/Thysrael/Horizon)'
CN_TZ = datetime.timezone(datetime.timedelta(hours=8))


def clean_text(raw: str) -> str:
    if not raw:
        return ''
    txt = html.unescape(re.sub(r'<[^>]+>', ' ', raw))
    return re.sub(r'\s+', ' ', txt).strip()


def parse_pub_datetime(pub_raw: str):
    if not pub_raw:
        return None
    pub_raw = pub_raw.strip()
    try:
        dt = email.utils.parsedate_to_datetime(pub_raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=CN_TZ)
    except Exception:
        pass
    for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            dt = datetime.datetime.strptime(pub_raw.replace('Z', '+0000'), fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=CN_TZ)
        except Exception:
            continue
    try:
        dt = datetime.datetime.fromisoformat(pub_raw.replace('Z', '+00:00'))
        return dt if dt.tzinfo else dt.replace(tzinfo=CN_TZ)
    except Exception:
        return None


def apply_compliance_guards(title: str, desc: str, src_name: str, date_str: str, clock_str: str):
    dt_txt = f"{date_str} {clock_str}".strip()
    facts = [f"{title}（原始出处：{src_name}，首发时间：{dt_txt}）"]
    info_gap = '个人观察（非投资建议）：请点开原文核实具体适用范围、生效日期与官方限定条件。'
    summary = (desc or title)[:160]

    # 1. 立法草案防误导护栏
    if DRAFT_LAW_RE.search(title) or DRAFT_LAW_RE.search(desc):
        if '尚未生效' not in title and '未生效' not in title:
            title = f"{title}（草案，尚未生效）"
        facts.insert(0, '【生效状态】当前仍处于立法草案/审议阶段，尚未正式颁布生效，具体条款以最终表决通过文本为准。')
        if '尚未生效' not in summary:
            summary = f"【草案尚未生效】{summary}"[:165]
        info_gap = '合规提醒：该内容为法律草案/审议稿，尚未正式实施，发布图文时切勿表述为“已生效新规”。'

    # 2. 央行逆回购操作额 vs 净投放/净回笼护栏
    if REPO_OP_RE.search(title) or REPO_OP_RE.search(desc):
        combined = f"{title} {desc}"
        net_m = re.search(r'(净投放|净回笼)\s*([0-9.,]+亿元)', combined)
        due_m = re.search(r'到期\s*([0-9.,]+亿元)|([0-9.,]+亿元)[^，。]{0,8}到期', combined)
        if net_m:
            net_str = f"{net_m.group(1)}{net_m.group(2)}"
            if net_m.group(1) not in title:
                title = f"{title}（实际{net_str}）"
            due_txt = f"，当日到期{due_m.group(1) or due_m.group(2)}" if due_m else ''
            facts.insert(0, f"【流动性口径】标题金额为当日操作额{due_txt}，公开市场实际实现{net_str}。")
        else:
            if '操作额' not in title and '净投放' not in title and '净回笼' not in title:
                title = f"{title}（为操作额，非实际净投放）"
            facts.insert(0, '【流动性口径】标题金额为央行当日公开市场操作额，实际净投放/净回笼需扣除当日逆回购到期量。')
        info_gap = '合规提醒：播报央行逆回购时必须区分「操作额」与「实际净投放/净回笼」（操作额减当日到期量），避免夸大放水规模。'

    return title, summary, facts, info_gap


def fetch_rss(src: dict, cutoff_ts: float, timeout: int):
    items = []
    target_url = src.get('url') or (
        'https://news.google.com/rss/search?q=' + urllib.parse.quote(src['query']) + '&hl=zh-CN&gl=CN&ceid=CN:zh-Hans'
    )
    req = urllib.request.Request(target_url, headers={'User-Agent': UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
    except Exception as e:
        tag = 'OPTIONAL-SKIP' if src.get('optional') else 'WARN'
        print(f"[{tag}] 拉取失败 {src['name']}: {e}")
        return items

    nodes = root.findall('.//item') + root.findall('.//{http://www.w3.org/2005/Atom}entry')
    weight = float(src.get('weight', 1.0))
    for node in nodes:
        raw_title = clean_text(
            node.findtext('title')
            or node.findtext('{http://www.w3.org/2005/Atom}title')
            or ''
        )
        title = MEDIA_SUFFIX_RE.sub('', raw_title).strip() or raw_title
        title = re.sub(r'(#快讯|__[^_]+$|（编辑[:：][^）]+）|\(编辑[:：][^)]+\)|\s*[-—–]\s*https?://\S+$|\|[^|]+_新浪新闻.*$)', '', title).strip()
        if ROUNDUP_RE.search(title):
            continue
        link = (node.findtext('link') or '').strip()
        if not link:
            link_el = node.find('{http://www.w3.org/2005/Atom}link')
            if link_el is not None:
                link = link_el.attrib.get('href', '').strip()
        pub_raw = (
            node.findtext('pubDate')
            or node.findtext('{http://www.w3.org/2005/Atom}published')
            or node.findtext('{http://www.w3.org/2005/Atom}updated')
            or node.findtext('{http://purl.org/dc/elements/1.1/}date')
            or ''
        ).strip()
        desc = clean_text(
            node.findtext('description')
            or node.findtext('{http://www.w3.org/2005/Atom}summary')
            or ''
        )
        if not title or len(title) < 6:
            continue

        pub_dt = parse_pub_datetime(pub_raw)
        if pub_dt is not None:
            if pub_dt.timestamp() < cutoff_ts:
                continue
            local_dt = pub_dt.astimezone(CN_TZ)
            date_str, clock_str = local_dt.strftime('%Y-%m-%d'), local_dt.strftime('%H:%M')
        else:
            now_cn = datetime.datetime.now(CN_TZ)
            date_str, clock_str = now_cn.strftime('%Y-%m-%d'), ''

        score = 7.2 + (weight - 1.0) * 1.5
        if ROUNDUP_RE.search(title):
            score -= 2.4
        if HIGH_VALUE_RE.search(title):
            score += 1.1
        if len(desc) >= 40:
            score += 0.3
        # 优先给包含具体数字/指标的标题轻微加权，去重时自动保留信息量更高的一条
        if re.search(r'\d+(?:\.\d+)?(?:亿元|万亿|%|个百分点)', title):
            score += 0.2

        title, summary, facts, info_gap = apply_compliance_guards(title, desc, src['name'], date_str, clock_str)
        profile = src.get('profile', '社会热点')
        impact = (
            '影响A股/理财' if profile == '金融投资'
            else ('民生保障/出行' if profile == '民生切身'
                  else ('大众易忽略' if profile == '冷门信息差' else '影响钱包/物价'))
        )
        items.append({
            'title': title,
            'shortTitle': title,
            'category': profile,
            'impact': impact,
            'sources': [src['name']],
            'date': date_str,
            'clock': clock_str,
            'url': link,
            'summary': summary,
            'facts': facts,
            'infoGap': info_gap,
            'score': round(min(10.0, max(1.0, score)), 1),
            'tags': [profile, src['name']]
        })
    return items


def _norm_title_for_dedup(title: str) -> str:
    s = title.replace('国内生产总值', 'GDP').replace('最终核实', '核实')
    s = re.sub(r'（[^）]*）|\([^)]*\)', '', s)
    s = re.sub(r'[^\u4e00-\u9fffA-Za-z0-9]', '', s)
    return s.upper()


def _char_bigrams(s: str) -> set:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i+2] for i in range(len(s) - 1)}


def _is_same_topic(title1: str, title2: str, th: float) -> bool:
    n1, n2 = _norm_title_for_dedup(title1), _norm_title_for_dedup(title2)
    # 明确的核心专题指纹（如统计局 GDP 核实、长三角发展指数、央行当日逆回购等）
    topic_rules = [
        ('GDP', '核实'),
        ('长三角', '发展指数'),
        ('央行', '逆回购'),
        ('托育服务法', '草案'),
        ('人民银行法', '草案'),
    ]
    for k1, k2 in topic_rules:
        if (k1 in n1 and k2 in n1) and (k1 in n2 and k2 in n2):
            return True
    b1, b2 = _char_bigrams(n1), _char_bigrams(n2)
    if not b1 or not b2:
        return False
    return (len(b1 & b2) / len(b1 | b2)) >= th


def dedup_and_quota(items: list, cfg: dict) -> list:
    items.sort(key=lambda x: (-x['score'], x['date'], x['clock']))
    min_score = float(cfg.get('min_score', 6.5))
    jaccard_th = min(float(cfg.get('dedup_jaccard_threshold', 0.36)), 0.32)
    kept = []

    for it in items:
        if it['score'] < min_score:
            continue
        if cfg.get('topic_dedup', True):
            merged = False
            for ex in kept:
                if _is_same_topic(it['title'], ex['title'], jaccard_th):
                    for s in it['sources']:
                        if s not in ex['sources']:
                            ex['sources'].append(s)
                    ex['score'] = round(min(10.0, ex['score'] + 0.2), 1)
                    merged = True
                    break
            if merged:
                continue
        kept.append(it)

    groups = cfg.get('digest', {}).get('category_groups', {})
    max_items = int(cfg.get('digest', {}).get('max_items', 16))
    counts, balanced = {}, []
    for it in kept:
        cat = it['category']
        cap = int(groups.get(cat, {}).get('limit', max_items))
        if counts.get(cat, 0) < cap:
            balanced.append(it)
            counts[cat] = counts.get(cat, 0) + 1
            if len(balanced) >= max_items:
                break
    return balanced


def write_digest_md(path: str, today_str: str, hours: int, items: list):
    lines = [
        f"# 抖闻工坊 · Horizon 每日实时核验简报 ({today_str})",
        "",
        f"> 抓取窗口：最近 {hours} 小时 | 精选条数：{len(items)} 条（已强化同题去重与合规防误导标注）",
        ""
    ]
    for idx, it in enumerate(items, 1):
        src_str = ' / '.join(it['sources'])
        dt_str = f"{it['date']} {it['clock']}".strip()
        lines.append(f"## {idx}. [{it['category']}] {it['title']}")
        lines.append(f"- **评分**：{it['score']}/10 | **首发时间**：{dt_str} | **来源**：{src_str}")
        if it['url']:
            lines.append(f"- **原文核验**：{it['url']}")
        lines.append(f"- **客观摘要**：{it['summary']}")
        lines.append("")
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))


def main():
    ap = argparse.ArgumentParser(description='抖闻工坊 Horizon 架构实时新闻采集器')
    ap.add_argument('-c', '--config', default='config.horizon.json', help='Horizon 风格配置文件路径')
    ap.add_argument('--hours', type=int, default=None, help='仅抓取最近 N 小时内首发的新闻')
    ap.add_argument('-o', '--output', default='data/latest_news.json', help='输出 JSON 路径')
    args = ap.parse_args()

    with open(args.config, 'r', encoding='utf-8') as f:
        cfg = json.load(f)

    hours = args.hours or int(cfg.get('hours', 24))
    timeout = int(cfg.get('timeout_seconds', 12))
    now_cn = datetime.datetime.now(CN_TZ)
    today_str = now_cn.strftime('%Y-%m-%d')
    cutoff_ts = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)).timestamp()

    rss_list = cfg.get('sources', {}).get('rss', [])
    all_items = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for batch in ex.map(lambda s: fetch_rss(s, cutoff_ts, timeout), rss_list):
            all_items.extend(batch)

    result = dedup_and_quota(all_items, cfg)
    out_dir = os.path.dirname(args.output) or '.'
    os.makedirs(out_dir, exist_ok=True)

    payload = {
        'date': today_str,
        'generated_at': now_cn.isoformat(),
        'hours': hours,
        'total_raw': len(all_items),
        'count': len(result),
        'items': result
    }

    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    js_path = os.path.join(out_dir, 'latest_news.js')
    with open(js_path, 'w', encoding='utf-8') as f:
        f.write('window.HORIZON_LATEST_NEWS = ')
        json.dump(payload, f, ensure_ascii=False)
        f.write(';\n')

    md_path = os.path.join(out_dir, 'latest_digest.md')
    write_digest_md(md_path, today_str, hours, result)

    print(f"[OK] {today_str} 采集完成：原始 {len(all_items)} 条 -> 去重配额后 {len(result)} 条")


if __name__ == '__main__':
    main()
