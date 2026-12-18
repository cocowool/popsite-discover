import argparse, json, re, sys
import requests
from bs4 import BeautifulSoup
from urllib.parse import urlparse, urlsplit, urlunsplit, parse_qsl, urlencode

HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
MAX_ENTRIES = 20          # 单 PR 最多检查条目，防滥用
FETCH_TIMEOUT = 8         # 主页只抓一次，礼貌爬取

# 高置信红线：命中即自动拒
STRONG_RED = re.compile(r'翻墙|科学上网|色情|成人视频|porn|博彩|赌博|赌场|注册机|激活码|破解版|keygen|刷量|刷粉|买粉|刷单|接码|账号买卖|荐股|带单|牛股|涨停板|炒币|非法集资|配资|包治百病', re.I)
# 代理类关键词：需与"商业词"共现才判红线，单独出现转人工（避免误伤技术讨论/游记）
PROXY_KW = re.compile(r'机场|梯子|vpn|v2ray|clash|shadowrocket|ssr|trojan|节点|代理|海外上网|上网教程', re.I)
COMMERCIAL_KW = re.compile(r'订阅|套餐|元/月|元/年|月付|年付|购买|充值|t\.me|telegram|电报|价格|优惠码', re.I)
# 聚合/导流信号：转人工，不自动拒
REVIEW_KW = re.compile(r'限免|优惠汇总|聚合|搬运|采集|资源站|导航站', re.I)

def get_root_domain(url):
    netloc = urlparse(url).netloc.lower()
    for p in ['www.', 'm.', 'blog.', 'docs.', 'dev.', 'app.']:
        if netloc.startswith(p): netloc = netloc[len(p):]
    for s in ['.com.cn', '.org.cn', '.net.cn', '.github.io', '.gitee.io', '.vercel.app', '.netlify.app']:
        if netloc.endswith(s): return netloc
    parts = netloc.split('.')
    return '.'.join(parts[-2:]) if len(parts) >= 2 else netloc

def normalize_url(url):
    sp = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(sp.query) if not k.lower().startswith(('utm_', 'spm', 'scm', 'from', 'ref'))]
    return urlunsplit((sp.scheme, sp.netloc, sp.path.rstrip('/'), urlencode(q), ''))

def load(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    return d if isinstance(d, list) else []

def homepage_text(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=FETCH_TIMEOUT, allow_redirects=True)
        if r.status_code != 200: return None
        soup = BeautifulSoup(r.text, 'html.parser')
        title = soup.title.get_text(strip=True) if soup.title else ''
        meta = soup.find('meta', attrs={'name': re.compile(r'^description$', re.I)})
        desc = meta.get('content', '') if meta else ''
        body = soup.get_text(' ', strip=True)[:3000]
        return f"{title} {desc} {body}".lower()
    except Exception:
        return None

def check_entry(e, base_roots):
    red, review = [], []
    name, url = e.get('name', '').strip(), e.get('url', '').strip()
    desc = e.get('description', '').strip()
    if not name or not url or not url.startswith('http'):
        review.append('缺少必填字段 name/url 或 url 非法')
    text = f"{name} {desc}".lower()
    if STRONG_RED.search(text): red.append('命中红线关键词(灰产/色情/赌博/盗版/违规金融等)')
    if PROXY_KW.search(text) and COMMERCIAL_KW.search(text): red.append('代理/机场类关键词+商业售卖词共现')
    elif PROXY_KW.search(text): review.append('提及代理/VPN类词，需人工确认是否售卖导流')
    if REVIEW_KW.search(text): review.append('疑似限免/聚合/导流站，需人工确认原创占比')
    if url and get_root_domain(url) in base_roots: review.append('根域名与已收录站点重复')
    # 主页只抓一次，补充 banner/正文证据（描述干净但首页挂机场广告的情况）
    if url and not red:
        ht = homepage_text(url)
        if ht is None: review.append('主页无法访问，需人工复核')
        else:
            if STRONG_RED.search(ht): red.append('主页内容命中红线关键词')
            if PROXY_KW.search(ht) and COMMERCIAL_KW.search(ht): red.append('主页存在代理/机场售卖广告(关键词+价格/订阅共现)')
    verdict = 'REDLINE' if red else ('REVIEW' if review else 'PASS')
    return verdict, red + review

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True); ap.add_argument('--head', required=True)
    ap.add_argument('--report', required=True); ap.add_argument('--json', required=True)
    a = ap.parse_args()
    base, head = load(a.base), load(a.head)
    base_roots = {get_root_domain(b.get('url', '')) for b in base}
    base_by_root = {get_root_domain(b.get('url', '')): b for b in base}
    targets = []
    for e in head:
        root = get_root_domain(e.get('url', ''))
        if root not in base_by_root or base_by_root[root] != e:
            targets.append(e)
    targets = targets[:MAX_ENTRIES]
    rows, overall = [], 'pass'
    for e in targets:
        v, reasons = check_entry(e, base_roots)
        rows.append((e, v, reasons))
        if v == 'REDLINE': overall = 'reject'
        elif v == 'REVIEW' and overall != 'reject': overall = 'review'
    # 生成友好评论
    lines = ["## 🤖 收录自动初审结论", ""]
    lines.append({"reject": "**结论：暂不收录（触发红线）**", "review": "**结论：需人工复核**", "pass": "**结论：初审通过 ✅**"}[overall])
    lines.append("")
    for e, v, reasons in rows:
        icon = {"REDLINE": "⛔", "REVIEW": "🔍", "PASS": "✅"}[v]
        lines.append(f"- {icon} **{e.get('name') or e.get('url')}** ({normalize_url(e.get('url',''))}) — {v}")
        for r in reasons: lines.append(f"  - {r}")
    lines += ["", "---", "本目录聚焦「认真原创记录的个人独立博客」，标准见 [CONTRIBUTING.md](../blob/main/CONTRIBUTING.md)。",
              "若因红线被拒：移除相关导流/售卖、转为以原创为主后欢迎再次提交；若为复核：维护者会尽快人工确认。祝写作顺利！"]
    with open(a.report, 'w', encoding='utf-8') as f: f.write('\n'.join(lines))
    with open(a.json, 'w', encoding='utf-8') as f:
        json.dump({"overall": overall, "entries": [{"name": e.get('name'), "url": e.get('url'), "verdict": v, "reasons": r} for e, v, r in rows]}, f, ensure_ascii=False)
    sys.exit(1 if overall == 'reject' else 0)

if __name__ == '__main__':
    main()