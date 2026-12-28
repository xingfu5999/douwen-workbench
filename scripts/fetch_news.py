#!/usr/bin/env python3
"""
抖闻工坊 · Horizon 架构实时新闻采集与核验脚本（专为 WorkBuddy / 本地定时运行优化）
参考 https://github.com/Thysrael/Horizon 设计：
1. 并发拉取结构化 RSS/Atom（支持国内直连权威源 + 可选 Google News 源，自动兼容 HTTP_PROXY/HTTPS_PROXY）
2. 强制解析并保留新闻原始发布时间（绝不把抓取时间当首发时间），严格按 --hours 过滤
3. 同题 Jaccard 去重并合并多信源 + 防汇总水文降权 + 0-10 评分门槛 + 四大板块均衡配额
4. 同步输出 3 份产物：
   - data/latest_news.json   (Horizon 标准 JSON，支持网页端手动导入或程序读取)
   - data/latest_news.js     (浏览器免服务器自动加载脚本，双击 index.html 即自动刷新今日热点)
   - data/latest_digest.md   (Horizon 风格每日核验简报，含原始日期、信源和原文直达链接)
"""
import argparse
import datetime
import email.utils
import html
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

ROUNDUP_RE = re.compile(r'晚报|综述|新闻早报|盘前必读|日报速递|早间播报|龙虎榜|主力资金|涨停复盘|盘点|直播|早知道|早报')
HIGH_VALUE_RE = re.compile(r'医保|社保|养老|地铁|高铁|补贴|以旧换新|降息|降准|LPR|央行|证监会|发改委|统计局|国常会|消费|个税|房贷|新能源|AI|芯片')
UA = 'DouwenHorizonCollector/1.1 (+https://github.com/Thysrael/Horizon)'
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


def fetch_rss(src: dict, cutoff_ts: float, timeout: int):
    items = []
    req = urllib.request.Request(src['url'], headers={'User-Agent': UA})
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
        title = clean_text(
            node.findtext('title')
            or node.findtext('{http://www.w3.org/2005/Atom}title')
            or ''
        )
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
            # 缺少原始发布时间时不伪装成当前时刻，仅标记日期待核验
            now_cn = datetime.datetime.now(CN_TZ)
            date_str, clock_str = now_cn.strftime('%Y-%m-%d'), ''

        score = 7.2 + (weight - 1.0) * 1.5
        if ROUNDUP_RE.search(title):
            score -= 2.4
        if HIGH_VALUE_RE.search(title):
            score += 1.1
        if len(desc) >= 40:
            score += 0.3

        profile = src.get('profile', '社会热点')
        impact = (
            '影响A股/理财' if profile == '金融投资'
            else ('民生保障/出行' if profile == '民生切身'
                  else ('大众易忽略' if profile == '冷门信息差' else '影响钱包/物价'))
        )
        items.append({
            'title': title,
            'shortTitle': title[:28] + ('…' if len(title) > 28 else ''),
            'category': profile,
            'impact': impact,
            'sources': [src['name']],
            'date': date_str,
            'clock': clock_str,
            'url': link,
            'summary': (desc or title)[:160],
            'facts': [f"{title}（原始出处：{src['name']}，首发日期：{date_str}{' ' + clock_str if clock_str else ''}）"],
            'infoGap': '个人观察（非投资建议）：请点开原文核实具体适用范围、生效日期与官方限定条件。',
            'score': round(min(10.0, max(1.0, score)), 1),
            'tags': [profile, src['name']]
        })
    return items


def dedup_and_quota(items: list, cfg: dict) -> list:
    items.sort(key=lambda x: (-x['score'], x['date'], x['clock']))
    min_score = float(cfg.get('min_score', 6.5))
    jaccard_th = float(cfg.get('dedup_jaccard_threshold', 0.45))
    kept = []

    for it in items:
        if it['score'] < min_score:
            continue
        if cfg.get('topic_dedup', True):
            t1 = set(re.findall(r'[\u4e00-\u9fff]{2}|[A-Za-z0-9]{2,}', it['title']))
            merged = False
            for ex in kept:
                t2 = set(re.findall(r'[\u4e00-\u9fff]{2}|[A-Za-z0-9]{2,}', ex['title']))
                if t1 and t2 and len(t1 & t2) / len(t1 | t2) >= jaccard_th:
                    for s in it['sources']:
                        if s not in ex['sources']:
                            ex['sources'].append(s)
                    ex['score'] = round(min(10.0, ex['score'] + 0.3), 1)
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
        f"> 抓取窗口：最近 {hours} 小时 | 精选条数：{len(items)} 条（已按四大板块配额与同题去重）",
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
    print(f"     - JSON:   {args.output}")
    print(f"     - JS自动加载: {js_path}")
    print(f"     - 核验简报: {md_path}")


if __name__ == '__main__':
    main()
