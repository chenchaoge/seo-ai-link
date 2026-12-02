"""
谷歌搜索挖外链的导入（菜单 12）：AI 在浏览器里按 references/google.md 搜到的结果写成 JSONL 文件（一行一个结果），
这里读进来、去掉竞品自己的域名、按外链网站去重（每个外链网站最多留 per_domain 个页面）、按封顶配额裁掉多出的外链网站，
再转成和 DataForSEO 一样的字段（没有的填 null），后面的自动预判、整理结果就不用区分来源
hits 文件每行：{"url": 页面网址, "title": 页面标题, "query": 用的搜索词, "page": 第几页}
封顶配额按同一个竞品目标之前各次分析结果里已有的外链网站算：配额 = MINING_CAP - 已有的外链网站数；
已有的外链网站再搜到不占配额、照常导入（预判时外链库里有整站结论的直接用）
"""

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from modules.backlink_fetcher import KEEP_FIELDS, count_domains
from modules.link_signals import bare_host
from modules.result_store import RESULTS_FILE

METHOD_GOOGLE = 'google'  # results.json 的 fetch.method：这批外链是谷歌搜索来的（DataForSEO 的没有这个字段）


def load_hits(path: Path, logger: logging.Logger) -> List[Dict]:
    """读 hits 文件：一行一个 JSON，没有 url 的、写坏的行跳过并计数"""
    hits, bad = [], 0
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if not line.strip():
            continue
        try:
            hit = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if not isinstance(hit, dict) or not (hit.get('url') or '').startswith('http'):
            bad += 1
            continue
        hits.append(hit)
    logger.info(f"谷歌搜索结果文件 {path}：{len(hits)} 条" + (f"，跳过写坏的 {bad} 行" if bad else ''))
    return hits


def is_own_site(url: str, target: str) -> bool:
    """这个结果是不是竞品自己的域名或子域名（谷歌的 -site: 挡不住所有，这里再去一遍）"""
    target_host, host = bare_host(target), bare_host(url)
    return bool(host) and (host == target_host or host.endswith('.' + target_host))


def previous_domains(analyses_dir: Path, target: str) -> Set[str]:
    """同一个竞品目标之前各次分析结果（DataForSEO 的、谷歌的都算）里已有的外链网站"""
    sites: Set[str] = set()
    if not analyses_dir.exists():
        return sites
    for run_dir in analyses_dir.iterdir():
        path = run_dir / RESULTS_FILE
        if not run_dir.is_dir() or not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except ValueError:
            continue
        if data.get('target') != target:
            continue
        sites.update(bare_host(b.get('domain_from') or '') for b in data.get('backlinks') or [])
    sites.discard('')
    return sites


def select_hits(hits: List[Dict], target: str, known_sites: Set[str], quota: int, per_domain: int) -> Tuple[List[Dict], Dict]:
    """
    按文件顺序（就是谷歌的排序）挑要导入的结果：同一网址只留一个；竞品自己的域名去掉；
    每个外链网站最多 per_domain 个页面；之前没挖到过的外链网站最多收 quota 个，之前挖到过的不占配额

    Returns:
        (留下的结果, 统计: own 竞品自己的、dup 重复网址、over_domain 超过每站上限、over_quota 超过配额、new_sites 新外链网站数)
    """
    stats = {'own': 0, 'dup': 0, 'over_domain': 0, 'over_quota': 0, 'new_sites': 0}
    seen_urls: Set[str] = set()
    per_site: Dict[str, int] = {}
    new_sites: Set[str] = set()
    kept = []
    for hit in hits:
        url = hit['url'].strip()
        site = bare_host(url)
        if not site or url in seen_urls:
            stats['dup'] += 1
            continue
        if is_own_site(url, target):
            stats['own'] += 1
            continue
        if per_site.get(site, 0) >= per_domain:
            stats['over_domain'] += 1
            continue
        if site not in known_sites and site not in new_sites:
            if len(new_sites) >= quota:
                stats['over_quota'] += 1
                continue
            new_sites.add(site)
        seen_urls.add(url)
        per_site[site] = per_site.get(site, 0) + 1
        kept.append(dict(hit, url=url))
    stats['new_sites'] = len(new_sites)
    return kept, stats


def to_backlinks(hits: List[Dict], target: str) -> List[Dict]:
    """转成 DataForSEO 外链的字段：有的只有来源网址、来源域名、页面标题，其余 null；url_to 填竞品目标"""
    url_to = target if '://' in target else f"https://{target}/"
    per_site: Dict[str, int] = {}
    for hit in hits:
        site = bare_host(hit['url'])
        per_site[site] = per_site.get(site, 0) + 1
    backlinks = []
    for hit in hits:
        host = urlsplit(hit['url']).netloc.split(':')[0].lower()
        item = {key: None for key in KEEP_FIELDS}
        item.update({'url_from': hit['url'], 'domain_from': host, 'url_to': url_to,
                     'page_from_title': (hit.get('title') or None), 'group_count': per_site[bare_host(hit['url'])]})
        backlinks.append(item)
    return backlinks


def fetch_meta(hits_total: int, backlinks: List[Dict], hits: List[Dict], cap: int, known: int) -> Dict:
    """results.json 的 fetch 一节：和 DataForSEO 的同样几项，另加 method、source（用了哪些搜索词）"""
    queries = list(dict.fromkeys(h.get('query') for h in hits if h.get('query')))
    return {'total_count': hits_total, 'fetched': len(backlinks), 'domains': count_domains(backlinks), 'cost': 0,
            'error': None, 'method': METHOD_GOOGLE,
            'source': '谷歌搜索：' + ('、'.join(queries) if queries else '搜索词没记') + f"；封顶 {cap} 个外链网站，之前已挖到 {known} 个"}


def hits_summary(stats: Dict, quota: int) -> Optional[str]:
    """导入时去掉了什么，给日志用；什么都没去掉返回 None"""
    parts = []
    if stats['own']:
        parts.append(f"竞品自己的域名 {stats['own']} 条")
    if stats['dup']:
        parts.append(f"重复网址 {stats['dup']} 条")
    if stats['over_domain']:
        parts.append(f"同一外链网站超过上限的 {stats['over_domain']} 条")
    if stats['over_quota']:
        parts.append(f"超过封顶配额（还能收 {quota} 个新外链网站）的 {stats['over_quota']} 条")
    return '去掉：' + '，'.join(parts) if parts else None
