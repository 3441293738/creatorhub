from __future__ import annotations

from datetime import datetime, timezone
import json
import shutil
import sys
from html import escape
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "app" / "web"
PREVIEW = ROOT / "preview"
GUIDE = ROOT / "guide"
SITE_BASE = "https://3441293738.github.io/creatorhub"
REPO_URL = "https://github.com/3441293738/creatorhub"
OG_IMAGE_URL = f"{SITE_BASE}/social-preview.png"
SOCIAL_PREVIEW_SRC = ROOT / "assets" / "social-preview.png"
HOME_TITLE = "CreatorHub · 本地优先 11 平台内容监控采集与矩阵运营工作台（在线体验）"
HOME_DESCRIPTION = (
    "CreatorHub 本地优先 11 平台内容监控采集与矩阵运营工作台在线预览：支持抖音、小红书、海外小红书(RedNote)、"
    "快手、视频号、哔哩哔哩、TikTok、Instagram、X (Twitter)、Facebook、YouTube 的采集监控、推荐流选题、"
    "作品增长预警、文案提取与 AI 拆解、矩阵群发、AdsPower 托管与 MCP。"
)
GUIDE_TITLE = "使用指南 · CreatorHub — 本地优先 11 平台内容监控采集与矩阵运营工作台"
GUIDE_DESCRIPTION = (
    "CreatorHub 使用指南与功能手册：覆盖抖音、小红书、海外小红书、快手、视频号、TikTok、哔哩哔哩、"
    "Instagram、X (Twitter)、Facebook、YouTube 十一大平台的账号矩阵与 AdsPower 托管、关键词与推荐流采集、"
    "作品增长监控预警、文案提取与 AI 拆解、矩阵群发、飞书/Webhook 通知及 MCP。"
)
PLATFORM_SLUGS = (
    "douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok",
    "bilibili", "instagram", "twitter", "facebook", "youtube",
)
GUIDE_IMAGES = (
    "overview-douyin.png", "accounts-list.png", "monitor-create.png",
    "monitor-comments.png", "share-download.png", "publish-workflow.png",
    "account-hub-dm.png", "autocomment-rules.png",
)


def _seo_head_tags(
    *,
    title: str,
    description: str,
    canonical_url: str,
    og_type: str = "website",
    include_description: bool = False,
    json_ld: dict | None = None,
) -> str:
    tags = []
    if include_description:
        tags.append(f'<meta name="description" content="{escape(description, quote=True)}">')
    tags.extend([
        f'<link rel="canonical" href="{escape(canonical_url, quote=True)}">',
        f'<meta property="og:type" content="{escape(og_type, quote=True)}">',
        '<meta property="og:site_name" content="CreatorHub">',
        '<meta property="og:locale" content="zh_CN">',
        f'<meta property="og:title" content="{escape(title, quote=True)}">',
        f'<meta property="og:description" content="{escape(description, quote=True)}">',
        f'<meta property="og:url" content="{escape(canonical_url, quote=True)}">',
        f'<meta property="og:image" content="{escape(OG_IMAGE_URL, quote=True)}">',
        '<meta property="og:image:width" content="1280">',
        '<meta property="og:image:height" content="640">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{escape(title, quote=True)}">',
        f'<meta name="twitter:description" content="{escape(description, quote=True)}">',
        f'<meta name="twitter:image" content="{escape(OG_IMAGE_URL, quote=True)}">',
    ])
    if json_ld is not None:
        payload = json.dumps(json_ld, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        tags.append(f'<script type="application/ld+json">{payload}</script>')
    return "\n".join(tags)


def _inject_before_head_close(html: str, snippet: str) -> str:
    marker = "</head>"
    if marker not in html:
        raise RuntimeError("</head> marker not found when injecting SEO metadata")
    return html.replace(marker, f"{snippet}\n{marker}", 1)


def _write_sitemap_and_robots(destination: Path, slugs: list[str]) -> None:
    lastmod = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    entries = [
        (f"{SITE_BASE}/", "weekly", "1.0"),
        (f"{SITE_BASE}/guide/", "weekly", "0.9"),
        *((f"{SITE_BASE}/guide/{slug}/", "weekly", "0.8") for slug in slugs),
    ]
    url_nodes = "\n".join(
        f"  <url>\n"
        f"    <loc>{escape(loc)}</loc>\n"
        f"    <lastmod>{lastmod}</lastmod>\n"
        f"    <changefreq>{freq}</changefreq>\n"
        f"    <priority>{priority}</priority>\n"
        f"  </url>"
        for loc, freq, priority in entries
    )
    sitemap = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{url_nodes}\n"
        "</urlset>\n"
    )
    (destination / "sitemap.xml").write_text(sitemap, encoding="utf-8")
    robots = f"User-agent: *\nAllow: /\n\nSitemap: {SITE_BASE}/sitemap.xml\n"
    (destination / "robots.txt").write_text(robots, encoding="utf-8")


def build_guide(destination: Path) -> list[str]:
    """Publish only explicitly approved public docs and sanitized screenshots."""
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(GUIDE / "guide.css", destination / "guide.css")
    guide_html = (GUIDE / "index.html").read_text(encoding="utf-8")
    guide_seo = _seo_head_tags(
        title=GUIDE_TITLE,
        description=GUIDE_DESCRIPTION,
        canonical_url=f"{SITE_BASE}/guide/",
        og_type="website",
        include_description=False,
        json_ld={
            "@context": "https://schema.org",
            "@type": "TechArticle",
            "headline": GUIDE_TITLE,
            "description": GUIDE_DESCRIPTION,
            "inLanguage": "zh-CN",
            "url": f"{SITE_BASE}/guide/",
            "image": OG_IMAGE_URL,
            "isPartOf": {"@type": "WebSite", "name": "CreatorHub", "url": f"{SITE_BASE}/"},
        },
    )
    (destination / "index.html").write_text(_inject_before_head_close(guide_html, guide_seo), encoding="utf-8")

    images = destination / "images"
    images.mkdir(exist_ok=True)
    for name in GUIDE_IMAGES:
        shutil.copy2(ROOT / "assets" / "screenshots" / name, images / name)
    platforms = json.loads((GUIDE / "platforms.json").read_text(encoding="utf-8"))
    built_slugs: list[str] = []
    allowed_slugs = set(PLATFORM_SLUGS)
    for slug, platform in platforms.items():
        if slug not in allowed_slugs:
            raise ValueError(f"Unknown documentation platform: {slug}")
        built_slugs.append(slug)
        chapters = []
        for feature in platform["features"]:
            steps = "".join(f"<li>{escape(step)}</li>" for step in feature["steps"])
            chapters.append(f'<section id="{escape(feature["anchor"])}"><h2>{escape(feature["title"])}</h2>'
                            f'<ol>{steps}</ol><a href="../#{escape(feature["anchor"])}">查看完整操作与故障处理 →</a></section>')
        links = ''.join(f'<a href="../{key}/">{escape(value["name"])}</a>' for key, value in platforms.items())
        limits = ''.join(f'<li>{escape(item)}</li>' for item in platform['limits'])
        toc = ''.join(f'<a href="#{escape(item["anchor"])}">{escape(item["title"])}</a>' for item in platform['features'])
        name = escape(platform['name'])
        page_title = f"{platform['name']}使用指南 · CreatorHub"
        page_desc = platform["intro"]
        page_canonical = f"{SITE_BASE}/guide/{slug}/"
        platform_seo = _seo_head_tags(
            title=page_title,
            description=page_desc,
            canonical_url=page_canonical,
            og_type="article",
            include_description=False,
            json_ld={
                "@context": "https://schema.org",
                "@type": "HowTo",
                "name": page_title,
                "description": page_desc,
                "inLanguage": "zh-CN",
                "url": page_canonical,
                "image": OG_IMAGE_URL,
            },
        )
        html = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(page_title)}</title>
<link rel="icon" type="image/svg+xml" href="../../favicon.svg">
<link rel="icon" href="../../favicon.ico" sizes="any">
<meta name="description" content="{escape(page_desc, quote=True)}">
{platform_seo}
<link rel="stylesheet" href="../guide.css"></head><body>
<a class="skip" href="#main">跳到正文</a><header class="topbar"><a class="brand" href="../">CreatorHub <span>使用指南</span></a><nav aria-label="平台指南">{links}</nav></header>
<div class="layout"><aside><nav class="toc" aria-label="本页目录"><p>{name}入门</p><a href="#start">登录与第一个任务</a>{toc}<p>通用帮助</p><a href="../#matrix">全平台矩阵与汇总</a><a href="../#feed-collections">首页推荐流采集</a><a href="../#growth-monitor">作品增长监控预警</a><a href="../#transcripts">视频/图文文案提取</a><a href="../#install">安装与启动</a><a href="../#notifications">通知与 Webhook</a><a href="../#queue">任务队列与风控</a><a href="../#browser-environment">浏览器与 AdsPower</a><a href="../#ai-agent">AI 助手与 MCP</a><a href="../#backup">更新与备份</a><a href="../#faq">常见问题</a><a href="https://creatorhub-help.chatgpt666.com/" target="_blank" rel="noopener noreferrer">在线 AI 诊断 ↗</a><a href="../">全部功能手册</a></nav></aside>
<main id="main"><section id="start"><div class="eyebrow">PLATFORM GUIDE</div><h1>{name}使用指南</h1><p class="lead">{escape(platform['intro'])}</p>
<div class="note">真实操作需要本地运行。还没装好？先看<a href="../#install">安装教程</a>。</div>
<h2>第一步：登录账号</h2><p>{escape(platform['login'])}</p><h2>第二步：完成第一个任务</h2><p>{escape(platform['first'])}</p><a href="../#{escape(platform['firstAnchor'])}">查看图文步骤 →</a>
<h3>开始前了解这些差异</h3><ul>{limits}</ul></section>{''.join(chapters)}<footer><span>教程随项目维护。遇到问题可先使用 <a href="https://creatorhub-help.chatgpt666.com/" target="_blank" rel="noopener noreferrer">在线 AI 故障诊断</a>、查阅 <a href="../#faq">常见问题</a>，或返回 <a href="../">指南首页</a>。</span></footer></main></div></body></html>'''
        folder = destination / slug
        folder.mkdir(exist_ok=True)
        (folder / "index.html").write_text(html, encoding="utf-8")
    return built_slugs


def build(destination: Path) -> None:
    destination = destination.resolve()
    if destination == ROOT or ROOT not in destination.parents:
        raise ValueError(f"preview destination must stay inside the repository: {destination}")
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)

    html = (SOURCE / "index.html").read_text(encoding="utf-8")
    html = html.replace('data-guide-base="https://3441293738.github.io/creatorhub/guide/"',
                        'data-guide-base="./guide/" data-preview="true"')
    html = html.replace("<title>CreatorHub</title>", f"<title>{escape(HOME_TITLE)}</title>", 1)
    home_seo = _seo_head_tags(
        title=HOME_TITLE,
        description=HOME_DESCRIPTION,
        canonical_url=f"{SITE_BASE}/",
        og_type="website",
        include_description=True,
        json_ld={
            "@context": "https://schema.org",
            "@type": "SoftwareApplication",
            "name": "CreatorHub",
            "applicationCategory": "MultimediaApplication",
            "operatingSystem": "Windows, macOS, Linux",
            "description": HOME_DESCRIPTION,
            "url": f"{SITE_BASE}/",
            "downloadUrl": f"{REPO_URL}/releases/latest",
            "softwareHelp": f"{SITE_BASE}/guide/",
            "image": OG_IMAGE_URL,
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        },
    )
    html = _inject_before_head_close(html, home_seo)
    # The static demo does not create real tasks or durable submission receipts.
    html = html.replace('<script src="/static/submissions.js"></script>', '')
    marker = '<script src="/static/app.js"></script>'
    replacement = '<script src="./demo-api.js"></script>\n<script src="./app.js"></script>'
    if marker not in html:
        raise RuntimeError("app script marker not found in app/web/index.html")
    html = html.replace(marker, replacement)
    # Early theme boot, shared tokens, favicons and shell interactions also work on Pages.
    for asset in ("appearance.js", "appearance.css", "engine-settings.js", "workspace-ui.js", "workbench.js", "workbench.css", "agent.css", "favicon.svg", "favicon.ico", "workbench.js.LEGAL.txt", "workbench-licenses.txt"):
        html = html.replace(f"/static/{asset}", f"./{asset}")
        shutil.copy2(SOURCE / asset, destination / asset)
    (destination / "index.html").write_text(html, encoding="utf-8")
    shutil.copy2(SOURCE / "app.js", destination / "app.js")
    shutil.copy2(PREVIEW / "demo-api.js", destination / "demo-api.js")
    announcements_file = ROOT / "app" / "announcements.json"
    if announcements_file.is_file():
        shutil.copy2(announcements_file, destination / "announcements.json")
    if SOCIAL_PREVIEW_SRC.is_file():
        shutil.copy2(SOCIAL_PREVIEW_SRC, destination / "social-preview.png")
    for verify_file in sorted(PREVIEW.glob("google*.html")):
        if verify_file.is_file():
            shutil.copy2(verify_file, destination / verify_file.name)
    built_slugs = build_guide(destination / "guide")
    _write_sitemap_and_robots(destination, built_slugs)
    (destination / ".nojekyll").write_text("", encoding="utf-8")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site"
    build(target if target.is_absolute() else ROOT / target)
    print(f"Built static preview: {target}")
