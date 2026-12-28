"""卡片链接阅读：读取 QQ 卡片消息里的网址并抓取标题与正文，抓不到如实说明"""

import html
import ipaddress
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_MAX_CHARS = 6000
MIN_MAX_CHARS = 500
HARD_MAX_CHARS = 20000
DEFAULT_TIMEOUT = 15
MAX_BODY_BYTES = 6 * 1024 * 1024
MAX_REDIRECTS = 5

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)
SKIP_EXT_RE = re.compile(
    r"\.(?:png|jpe?g|gif|webp|bmp|ico|svg|mp4|m4v|mov|avi|mkv|flv|mp3|m4a|wav|flac|css|js|json|woff2?|ttf|otf|zip|rar|7z|apk|exe|dmg|iso)(?:[?#]|$)",
    re.I,
)
DEFAULT_BLOCKED = ("pan.quark.cn", "pan.baidu.com", "aliyundrive.com", "alipan.com")
PRIORITY_HOSTS = [
    r"(^|\.)mp\.weixin\.qq\.com$", r"(^|\.)qqdocurl$", r"(^|\.)docs\.qq\.com$",
    r"(^|\.)bilibili\.com$", r"(^|\.)b23\.tv$", r"(^|\.)douyin\.com$",
    r"(^|\.)iesdouyin\.com$", r"(^|\.)zhihu\.com$", r"(^|\.)zhuanlan\.zhihu\.com$",
    r"(^|\.)weibo\.(com|cn)$", r"(^|\.)t\.cn$", r"(^|\.)xiaohongshu\.com$",
    r"(^|\.)xhslink\.com$", r"(^|\.)github\.com$", r"(^|\.)gitee\.com$",
]
DEAD_HOST_RE = re.compile(
    r"(^|\.)(?:sj\.qq\.com|dldir1\.qq\.com|dldir1\.v\.qq\.com|a\.app\.qq\.com|appdl\.(?:cdn|h2)\.(?:huawei|xiaomi|oppo|vivo)\.[a-z.]+)$",
    re.I,
)
URL_STOP = r'\s"\'<>\\()\[\]{}，。！？；：、（）【】《》「」『』“”‘’…—～·'


def decode_entities(s):
    return html.unescape(str(s or ""))


def safe_decode(s):
    out = str(s or "")
    for _ in range(3):
        nxt = out
        try:
            nxt = urllib.parse.unquote(out)
        except Exception:
            pass
        nxt = nxt.replace("\\u0026", "&").replace("\\/", "/").replace("&amp;", "&")
        if nxt == out:
            break
        out = nxt
    return out


def safe_host(url):
    try:
        return urllib.parse.urlparse(str(url)).hostname.lower()
    except Exception:
        return ""


def unwrap_url(raw):
    first = str(raw or "").strip()
    if not first:
        return ""
    p = urllib.parse.urlparse(first)
    if p.hostname and (p.hostname.endswith("c.pc.qq.com") or p.hostname == "url.cn"):
        qs = urllib.parse.parse_qs(p.query)
        for key in ("pfurl", "url", "target", "u"):
            for val in qs.get(key, []):
                cand = safe_decode(val)
                if cand.startswith(("http://", "https://")):
                    return cand
    return first


def is_usable_link(raw):
    s = str(raw or "").strip()
    if not s.startswith(("http://", "https://")) or len(s) > 2048:
        return False
    if SKIP_EXT_RE.search(s):
        return False
    host = safe_host(s)
    if not host or host in ("localhost",) or host.endswith((".local", ".localhost")):
        return False
    if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", host):
        return False
    return True


def priority_of(url):
    host = safe_host(url)
    if not host:
        return 99
    if DEAD_HOST_RE.search(host):
        return 90
    for i, pat in enumerate(PRIORITY_HOSTS):
        if re.search(pat, host, re.I):
            return i
    return 40


def extract_urls(text, max_n=5):
    raw = str(text or "")
    found = []

    def scan(s):
        for m in re.finditer(r"https?://[^" + URL_STOP + r"]+", s, re.I):
            found.append(m.group(0))

    scan(raw)
    if "\\/" in raw or "\\u0026" in raw.lower():
        scan(safe_decode(raw))
    seen, ranked = set(), []
    for u in found:
        u = u.rstrip('\\"\',.;')
        if not is_usable_link(u):
            continue
        u = unwrap_url(u)
        key = u.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        host = safe_host(u)
        if any(host == b or host.endswith("." + b) for b in DEFAULT_BLOCKED):
            continue
        ranked.append(u)
    ranked.sort(key=priority_of)
    return ranked[:max_n]


def assert_public_url(url):
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https"):
        raise ValueError("只支持 http/https 链接")
    if p.username or p.password:
        raise ValueError("链接里不允许带账号密码")
    host = (p.hostname or "").lower().strip("[]")
    if not host:
        raise ValueError("链接没有域名")
    if host == "localhost" or host.endswith((".localhost", ".local")):
        raise ValueError("禁止访问内网/本机地址")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except Exception as exc:
            raise ValueError("域名解析失败：%s" % host) from exc
        addrs = [i[4][0] for i in infos]
        if not addrs:
            raise ValueError("域名解析失败：%s" % host)
        for a in addrs:
            ip = ipaddress.ip_address(a)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                raise ValueError("域名指向内网地址，已拒绝：%s" % host)
        return host
    if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved or addr.is_multicast:
        raise ValueError("禁止访问内网/本机地址")
    return host


def fetch_page(url, timeout=DEFAULT_TIMEOUT, max_chars=DEFAULT_MAX_CHARS):
    """安全抓取网页，逐跳重定向都做内网校验，返回 {title, text, finalUrl, truncated}。"""
    cur = url
    headers = {"User-Agent": MOBILE_UA, "Accept-Language": "zh-CN,zh;q=0.9"}
    for _ in range(MAX_REDIRECTS):
        assert_public_url(cur)
        req = urllib.request.Request(cur, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            final_url = r.geturl()
            ctype = r.headers.get("Content-Type", "")
            raw = r.read(MAX_BODY_BYTES)
        m = re.search(r"charset\s*=\s*[\"']?([\w-]+)", ctype, re.I)
        enc = (m.group(1) if m else "utf-8").lower()
        if enc in ("gb2312", "gbk", "gb18030"):
            enc = "gb18030"
        try:
            body = raw.decode(enc, "replace")
        except LookupError:
            body = raw.decode("utf-8", "replace")
        title, text = extract_article(body, max_chars=max_chars)
        return {"title": title, "text": text, "finalUrl": final_url, "truncated": False}
    raise ValueError("重定向次数过多")


def html_to_text(s):
    t = re.sub(r"<!--[\s\S]*?-->", " ", str(s or ""))
    t = re.sub(r"<(script|style|noscript|template|svg|canvas|iframe|object|embed)\b[\s\S]*?</\1\s*>", " ", t, flags=re.I)
    t = re.sub(r"<(?:br|hr)\s*\/?>", "\n", t, flags=re.I)
    t = re.sub(r"</(?:p|div|section|article|li|ul|ol|tr|h[1-6]|blockquote|dd|dt|figcaption|header|footer|table)\s*>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]*>", " ", t)
    t = decode_entities(t)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t\u00a0\u3000]+", " ", t).strip())


def extract_article(html_text, max_chars=DEFAULT_MAX_CHARS):
    limit = max(MIN_MAX_CHARS, min(HARD_MAX_CHARS, int(max_chars or DEFAULT_MAX_CHARS)))
    title = ""
    mt = re.search(r"<title[^>]*>([\s\S]*?)</title>", html_text, re.I)
    if mt:
        title = html_to_text(mt.group(1)).strip()
    for prop in ("og:title", "twitter:title"):
        if title:
            break
        for tag in re.findall(r"<meta\b[^>]*>", html_text, re.I):
            if prop in tag:
                mc = re.search(r'content\s*=\s*["\']([^"\']*)["\']', tag, re.I)
                if mc:
                    title = decode_entities(mc.group(1)).strip()
                    break
    desc = ""
    for prop in ("description", "og:description"):
        for tag in re.findall(r"<meta\b[^>]*>", html_text, re.I):
            if prop in tag:
                mc = re.search(r'content\s*=\s*["\']([^"\']*)["\']', tag, re.I)
                if mc:
                    d = html_to_text(mc.group(1)).strip()
                    if len(d) > len(desc):
                        desc = d
    # 优先取正文容器
    body = html_text
    containers = re.findall(
        r"<(article|main|div|section)\b[^>]*(?:class|id)\s*=\s*[\"'][^\"']*(?:content|article|js_content|post|body|detail)[^\"']*[\"'][^>]*>([\s\S]*?)</\1>",
        html_text, re.I,
    )
    if containers:
        body = max((c[1] for c in containers), key=len)
    text = html_to_text(body)
    if len(text) < 80 and desc:
        text = (desc + "\n" + text).strip()
    # 去掉重复的标题行
    if title and text.startswith(title):
        text = text[len(title):].strip()
    return title[:200], text[:limit]


def _load_message(ctx, mid):
    """从运行环境的消息缓存里按 #消息id 找原始消息文本/卡片 JSON。"""
    root = os.environ.get("QQ_CARD_MSG_DIR") or os.path.join(os.getcwd(), "qq-card-messages")
    for name in ("%s.json" % mid, "msg_%s.json" % mid, "%s.txt" % mid):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            try:
                raw = open(p, "r", encoding="utf-8").read()
                if p.endswith(".json"):
                    d = json.loads(raw)
                    if isinstance(d, dict):
                        return {"text": str(d.get("text") or ""), "card": d.get("card") or d.get("json") or ""}
                return {"text": raw.strip(), "card": ""}
            except Exception:
                continue
    # 直接把输入里贴的链接/JSON 当内容处理
    return {"text": str(getattr(ctx, "text", "") or ""), "card": ""}


def _urls_from_card(payload):
    """从卡片 JSON / 转义文本里按优先级提取网址。"""
    s = safe_decode(str(payload or ""))
    return extract_urls(s, max_n=5)


async def read_card(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:] if a) if isinstance(args, (list, tuple)) else str(args)
    tail = tail.strip()
    text = str(getattr(ctx, "text", "") or "")
    mid = re.sub(r"^[#＃]", "", tail.split()[0]) if tail else ""
    if mid and re.match(r"^-?\d+$", mid):
        info = _load_message(ctx, mid)
        urls = _urls_from_card(info.get("card")) or _urls_from_card(info.get("text"))
    else:
        urls = _urls_from_card(tail or text)

    if not urls:
        return await ctx.reply("没有从卡片/链接里找到可访问的网页地址。纯小程序卡片或链接已过期时，请让群友把正文粘出来。")
    errs = []
    for u in urls[:3]:
        try:
            r = fetch_page(u, max_chars=DEFAULT_MAX_CHARS)
            title = ("【%s】\n" % r["title"]) if r["title"] else ""
            body = r["text"] or "（网页没有正文内容）"
            return await ctx.reply("%s%s\n（来源：%s）" % (title, body[:DEFAULT_MAX_CHARS], r["finalUrl"]))
        except Exception as e:
            errs.append("%s：%s" % (u[:80], e))
    return await ctx.reply("卡片链接打不开。\n" + "\n".join(errs) + "\n照实告诉群友读不到，不要编内容。")


COMMANDS = {
    "/读卡片": read_card,
    "/read_card": read_card,
}
