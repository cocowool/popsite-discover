import json
import feedparser
import requests
from bs4 import BeautifulSoup
import time
import os
from collections import Counter

# ==========================================
# 路径配置：blogs.json 为唯一数据源（统一维护）
# ==========================================
script_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(script_dir)

BLOGS_JSON_PATH   = os.path.join(project_root, 'data', 'blogs.json')
LATEST_POSTS_PATH = os.path.join(project_root, 'data', 'latest_posts.json')

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36'
}

def get_webpage_title(url):
    """如果 name 为空，尝试从网页获取 title"""
    try:
        res = requests.get(url, timeout=10, headers=HEADERS, allow_redirects=True)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, 'html.parser')
        if soup.title and soup.title.string:
            return soup.title.string.strip()
    except Exception:
        pass
    return ""

def fetch_feed(rss_url):
    """用浏览器 UA + 超时抓取 RSS 字节，返回 (feed, http_ok)。
    避免 feedparser 自带 UA 被 WAF 拦截，并能拿到 HTTP 状态码。"""
    try:
        res = requests.get(rss_url, timeout=10, headers=HEADERS, allow_redirects=True)
        if res.status_code != 200:
            return None, False
        return feedparser.parse(res.content), True
    except Exception:
        return None, False

def process_blogs():
    if not os.path.exists(BLOGS_JSON_PATH):
        print(f"❌ 找不到文件: {BLOGS_JSON_PATH}")
        return

    with open(BLOGS_JSON_PATH, 'r', encoding='utf-8') as f:
        blogs = json.load(f)

    latest_posts = []
    today = time.strftime('%Y-%m-%d', time.localtime())
    changed_count = 0

    print(f"🚀 开始处理 {len(blogs)} 个博客...\n")

    for i, blog in enumerate(blogs):
        name = blog.get('name', '').strip()
        url  = blog.get('url', '').strip()
        rss  = blog.get('rss', '').strip()

        print(f"[{i+1}/{len(blogs)}] 处理: {name or url}")

        # 收集本条变更，最后统一应用（无变化则完全不写）
        changes = {}
        new_status = blog.get('status', 'no_rss')

        # 补全空 Name
        if not name and url:
            name = get_webpage_title(url)
            if name:
                changes['name'] = name
                print(f"   🔍 自动补全名称: {name}")

        # 清理无效占位符 RSS
        if ('johndoe.com' in rss or 'example.com' in rss) and blog.get('rss'):
            rss = ""
            changes['rss'] = ""

        # 多语言字段补齐（只补缺失，不覆盖已有值）
        if 'lang' not in blog:
            changes['lang'] = 'zh'

        # 1. 存活检查：区分"确认死亡"与"临时故障"
        home_state = 'alive'
        try:
            res = requests.get(url, timeout=10, headers=HEADERS, allow_redirects=True)
            if res.status_code == 200:
                home_state = 'alive'
            elif res.status_code in (404, 410):
                home_state = 'dead'          # 明确失效
            else:
                home_state = 'transient'     # 403/5xx 等，可能 WAF/临时故障
        except Exception:
            home_state = 'transient'         # 网络异常，不降级

        if home_state == 'dead':
            new_status = 'archived'
            print(f"   ❌ 404/410 确认失效 → archived")
        elif home_state == 'transient':
            new_status = blog.get('status', 'no_rss')
            print(f"   ⚠️ 首页临时不可达，保留原状态 {new_status}，下次重试")
        elif rss:
            # 2. RSS 检查与抓取（bozo 容错版）
            feed, http_ok = fetch_feed(rss)
            if not http_ok:
                new_status = blog.get('status', 'no_rss')
                print(f"   ⚠️ RSS 请求失败(网络/HTTP)，保留原状态 {new_status}")
            elif feed and feed.entries:
                new_status = 'active'
                if feed.bozo:
                    print(f"   ⚠️ XML 小瑕疵(bozo={type(feed.bozo_exception).__name__})，entries 可用 → 仍判 active")
                entry = feed.entries[0]
                title = entry.get('title', '无标题')
                link  = entry.get('link', url)

                pub_date = "未知时间"
                if entry.get('published_parsed'):
                    pub_date = time.strftime('%Y-%m-%d', entry.published_parsed)
                elif entry.get('updated_parsed'):
                    pub_date = time.strftime('%Y-%m-%d', entry.updated_parsed)

                latest_posts.append({
                    "blog_name": name,
                    "blog_url": url,
                    "title": title,
                    "link": link,
                    "pub_date": pub_date,
                    "lang": blog.get('lang', 'zh')
                })
                print(f"   ✅ active | {title[:30]}... ({pub_date})")
            else:
                new_status = 'no_rss'
                print(f"   ⚠️ 成功获取但无 entries → no_rss")
        else:
            new_status = 'no_rss'
            print(f"   ⚠️ 无 RSS 地址 → no_rss")

        # 3. 记录状态变更
        if new_status != blog.get('status'):
            changes['status'] = new_status

        # 4. 只有实际变更才落笔，并记录更新日期
        if changes:
            blog.update(changes)
            blog['updated_date'] = today
            changed_count += 1

        time.sleep(1.5)  # 礼貌爬取

    # 5. 有变更才写 blogs.json（零 diff = 零冲突机会）
    if changed_count:
        with open(BLOGS_JSON_PATH, 'w', encoding='utf-8') as f:
            json.dump(blogs, f, ensure_ascii=False, indent=4)
        print(f"\n💾 已更新 {BLOGS_JSON_PATH}：{changed_count} 条变更（含 updated_date）")
    else:
        print(f"\n🔒 所有记录均无变化，blogs.json 保持原样。")

    # 6. 生成最新文章列表
    def sort_key(x):
        return x['pub_date'] if x['pub_date'] != '未知时间' else '0000-00-00'
    latest_posts.sort(key=sort_key, reverse=True)

    with open(LATEST_POSTS_PATH, 'w', encoding='utf-8') as f:
        json.dump(latest_posts, f, ensure_ascii=False, indent=4)

    counts = Counter(b.get('status', 'no_rss') for b in blogs)
    print(f"💾 已生成 {LATEST_POSTS_PATH}，共 {len(latest_posts)} 篇最新文章。")
    print(f"📊 状态汇总: active={counts.get('active', 0)} | no_rss={counts.get('no_rss', 0)} | archived={counts.get('archived', 0)}")

if __name__ == "__main__":
    process_blogs()