"""BDIX Curator: find the BDIX media / FTP / live TV servers reachable from this connection.

Every candidate is downloaded and its content is classified, because "it answered"
says little: most dead servers are now ISP homepages, parked domains or casino spam.
"""
import argparse
import concurrent.futures
import html
import os
import re
import sys
import time
import webbrowser
from collections import namedtuple
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests
import urllib3

# Many of these servers use self-signed or expired certificates. Pages are only read, never trusted.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Public pages the server lists come from. The saved *source.txt files are only a fallback.
SOURCES = {
    "FTP": [
        "https://sites.google.com/view/bdixftpserverlist/media-ftp-servers",
        "http://ftp.com.bd/ftp-server/movieserver.html",
    ],
    "LiveTV": [
        "https://sites.google.com/view/bdixftpserverlist/live-tv-servers",
        "http://ftp.com.bd/ftp-server/livetv.html",
    ],
}

# --- CONFIGURATION ---
# If the filter gets a site wrong, put its host name here, e.g. {"example.com"}
ALWAYS_SHOW = set()
ALWAYS_HIDE = set()

DISCOVERY_ROUNDS = 2      # how many times to follow links from good pages to unlisted servers
WORKERS = 60
CONNECT_TIMEOUT = 4       # seconds
READ_TIMEOUT = 8          # seconds without any data
TOTAL_TIMEOUT = 12        # seconds for one page
MAX_BYTES = 300_000       # enough of a page to classify it
MAX_SCRIPT_BYTES = 3_000_000

HEADERS = {
    # A shortened user agent gets "406 Not Acceptable" from many shared hosts
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Encoding": "gzip, deflate",   # urllib3 crashes on some zstd replies
    "Accept-Language": "en-US,en;q=0.9,bn;q=0.8",
}

# Never candidates: social networks, CDNs, site builders, domain shops
BLOCKED_DOMAINS = (
    "google.com", "googleapis.com", "gstatic.com", "googleusercontent.com", "goo.gl",
    "facebook.com", "fb.com", "youtube.com", "youtu.be", "twitter.com", "x.com",
    "instagram.com", "tiktok.com", "whatsapp.com", "wa.me", "t.me", "linkedin.com",
    "cloudflare.com", "jsdelivr.net", "bootstrapcdn.com", "jquery.com", "unpkg.com",
    "amazon.com", "microsoft.com", "yahoo.com", "bing.com", "doubleclick.net",
    "blogger.com", "blogspot.com", "wordpress.com", "wordpress.org", "wixsite.com",
    "github.com", "github.io", "medium.com", "w3schools.com", "w3.org", "schema.org",
    "pastebin.com", "hugedomains.com", "brandpa.com", "apple.com",
    "browsehappy.com", "larsjung.de", "apache.org", "nginx.org", "nginx.com",
)

# --- CLASSIFICATION RULES ---
def rx(pattern):
    return re.compile(pattern, re.I)

PARKED = rx(
    r"domain (?:name )?(?:is|may be|for) (?:for )?sale|buy this domain|domain (?:registration )?(?:has )?expired"
    r"|domain has been seized|domain is (?:coming soon|parked)|parking page|sedoparking|parkingcrew"
    r"|location\.href\s*=\s*[\"']/lander|\?ch=1&js=ey|<title>Redirecting\.\.\.</title>|window\.__gpr="
)
DEAD = rx(
    r"account suspended|website has been stopped|site maintenance|under maintenance|under construction"
    r"|^coming soon$|- coming soon$"
)
DEFAULT_PAGE = rx(
    r"default page|test page|welcome to nginx|^iis windows|apache tomcat|cyberpanel installed|^it works"
)
ADMIN = rx(
    r"log ?server|prtg|mikrotik|routeros|webfig|router|phpmyadmin|cpanel|billing|isp bill|zabbix|cacti"
    r"|bot verification|captive|hotspot"
)
SPAM = rx(
    r"casino|betting|\bbet\b|melbet|1xbet|\bslots?\b|\bsitus\b|\bjudi\b|\btogel\b|bermain game|crazy time|开云|体育|娱乐城"
)
ARTICLES = rx(r"\b(?:guides?|blog|news|reviews?|articles?)\b")
CHALLENGE = rx(r"^just a moment|attention required")
NETWORK_DENIED = rx(r"network is not allowed|not allowed to access this service|only for .{0,30}(?:users|clients|customers)")

MEDIA_SERVER = rx(r"\b(?:emby|jellyfin|plex media server|plex web)\b")
# Words in a title or host name that say "this site is for watching or downloading"
MEDIA_NAME = rx(
    r"movies?|cine(?:ma|plex|hub|flix)|films?\b|flix|\bflex|plex\b|\bftp|ftp\b|\bvod\b|stream(?:ing)?\b"
    r"|tv ?(?:shows?|series)|live ?tv|ip ?tv|\btv\b|\btv\.|tv\.|download cent|media ?server|entertainment hub"
    r"|\bwatch\b|hdtv|bongobd|bioscope|\bmedia\.|\bfs\d*\.|\bemby|showtime|torrent|server dashboard"
)
# Content vocabulary. Many *different* words mean a catalogue; an ISP advert uses only a few.
CATALOGUE = {name: rx(p) for name, p in {
    "movies": r"\bmovies?\b", "series": r"\b(?:tv|web) ?(?:series|shows?)\b|\bseries\b",
    "hindi": r"\bhindi\b|\bbollywood\b", "english": r"\bhollywood\b|\benglish (?:movies?|tv)\b",
    "south": r"\btamil\b|\btelugu\b|\bsouth indian\b", "bangla": r"\bbangla (?:movies?|tv)\b|\bkolkata\b",
    "dubbed": r"\bdubbed\b|\bdual audio\b", "anime": r"\banim(?:e|ation|ated)\b|\bcartoons?\b",
    "genre": r"\bthriller\b|\bhorror\b|\bromance\b|\bsci-?fi\b", "imdb": r"\bimdb\b|\btmdb\b",
    "quality": r"\b(?:1080p|720p|2160p|bluray|web-?rip|web-?dl|hdrip)\b", "season": r"\bseason \d|\bepisodes?\b",
    "genres": r"\bgenres?\b|\btrending\b|\bwatchlist\b", "channels": r"\b(?:all|live|gold|tv) channels?\b",
    "livetv": r"\blive ?tv\b", "stations": r"\b(?:somoy|jamuna|ntv|atn|gtv|t sports|star jalsha|channel i|zee bangla)\b",
}.items()}
CHANNEL_PLAYER = rx(r"\.m3u8|hls(?:\.min)?\.js|clappr|jwplayer|flowplayer|video\.?js")

ISP_NAME = rx(
    r"\bisps?\b|internet|broad ?band|fib(?:er|re)|network|service provider|\bonline\b(?! tv)|communications?\b"
    r"|telecom|technolog|\bnet\b|cable|software|ইন্টারনেট|ব্রডব্যান্ড"
)
ISP_WORDS = {name: rx(p) for name, p in {
    "speed": r"\b\d+ ?mbps\b", "provider": r"internet service provider|\bisp\b", "broadband": r"broad ?band",
    "package": r"\b(?:internet|our|home|corporate) (?:packages?|plans?|connection)\b|প্যাকেজ",
    "btrc": r"\bbtrc\b", "bill": r"\bpay ?(?:your )?bills?\b|\bbkash\b|বিল পরিশোধ", "fiber": r"\bfib(?:er|re)\b|ফাইবার",
    "coverage": r"\bcoverage\b", "support": r"\b24/7\b", "uplink": r"\bnttn\b|\bip transit\b|\bbandwidth\b",
}.items()}

LISTING = rx(r"<title>\s*(?:index of|[\w.:-]+ - /|index - powered by h5ai|directory listing)|powered by h5ai|<h1>\s*index of")
MEDIA_FILE = rx(r"\.(?:mkv|mp4|avi|m4v|webm|mp3|iso|rar|m3u8?)$")
MEDIA_FOLDER = rx(
    r"movies?|films?|series|tv|shows?|anim|cartoon|bangla|hindi|english|bollywood|hollywood|tamil|dubbed|games?"
    r"|software|music|songs?|videos?|drama|tutorials?|season|\b(?:hdd|disk|nas|data|ftps?|file|files|media|server)"
    r"|\d ?tb|emby|\b(?:19|20)\d\d\b|1080p|720p"
)
WEB_JUNK = rx(r"^(?:cgi-bin|assets|css|js|fonts|img|images|vendor|wp.*|php\.ini|index\.\w+|favicon.*|.*\.sql|.*\.(?:php|js|css|txt|png|jpg|zip))$")
PORTAL_LINK = rx(r"ftp|movies?|flix|plex|\btv\b|live|bioscope|chorki|bdix|server|media|cine|stream")

COMPANY = "internet provider or company site"
MEDIA, PORTAL, UNSURE, JUNK = "media", "portal", "unsure", "junk"

Page = namedtuple("Page", "url final status headers body")
Result = namedtuple("Result", "url group reason title final fingerprint leads")


# --- URL HELPERS ---
def host_of(url):
    return (urlparse(url).hostname or "").lower().removeprefix("www.")

def in_domains(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)

def normalize(link):
    """Return a clean http(s) URL, or None if it cannot be a server."""
    link = html.unescape(link).strip()
    try:
        parsed = urlparse(link)
        if parsed.hostname and in_domains(parsed.hostname.lower(), ("google.com",)) and parsed.path == "/url":
            parsed = urlparse(parse_qs(parsed.query).get("q", [""])[0])   # Google Sites link wrapper
        host, port = (parsed.hostname or "").lower(), parsed.port
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not re.fullmatch(r"[a-z0-9.-]+\.[a-z0-9-]+", host):
        return None
    if in_domains(host, BLOCKED_DOMAINS):
        return None
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    return f"{parsed.scheme}://{netloc}{parsed.path.rstrip('/')}"

def server_key(url):
    """http/https and www/non-www versions are the same server."""
    parsed = urlparse(url)
    port = f":{parsed.port}" if parsed.port else ""
    return host_of(url) + port + parsed.path.rstrip("/")

def root_of(url):
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"

def is_root(url):
    return not urlparse(url).path.strip("/")


# --- SERVER LISTS ---
def app_dir():
    """Folder of the .exe or script. Unlike PyInstaller's temp folder, it survives a restart."""
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent

def read_list(kind):
    links = {}
    bundled = Path(getattr(sys, "_MEIPASS", app_dir()))
    for folder in dict.fromkeys((bundled, app_dir())):
        path = folder / f"{kind}source.txt"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                url = normalize(line)
                if url:
                    links.setdefault(server_key(url), url)
    return links

def read_source(source):
    """Return the servers a public page links to; empty if the page is unavailable."""
    try:
        response = requests.get(source, timeout=(5, 20), headers=HEADERS)
        response.raise_for_status()
    except requests.RequestException:
        return {}
    links = {}
    # Only real links: page source is also full of script, font and schema addresses
    for href in re.findall(r"<a\b[^>]*?\bhref\s*=\s*[\"']([^\"']+)", response.text, re.I):
        url = normalize(href)
        if url and host_of(url) != host_of(source):
            links.setdefault(server_key(url), url)
    return links

def get_server_list(kind, update=True):
    """Return (links, fresh): the public list, or the saved one where public pages are unavailable."""
    if not update:
        return read_list(kind), False
    print(f"  {'Getting server list':<{LABEL_WIDTH}}", end="", flush=True)
    pages = [read_source(source) for source in SOURCES[kind]]
    links = {}
    for page in pages:
        for key, url in page.items():
            links.setdefault(key, url)
    if all(pages):
        print(f"{len(links)} addresses from {len(pages)} public pages")
        return links, True
    # Fill the gap left by any missing page from the last saved list
    saved = read_list(kind)
    print(f"{sum(map(bool, pages))} of {len(pages)} public pages available, using the saved list too")
    return {**saved, **links}, False

def save_list(kind, links):
    try:
        (app_dir() / f"{kind}source.txt").write_text("\n".join(sorted(links.values())) + "\n", encoding="utf-8")
    except OSError as error:
        print(f"Could not save the list: {error}")


# --- FETCHING ---
def download(url, limit=MAX_BYTES):
    deadline = time.monotonic() + TOTAL_TIMEOUT
    with requests.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), headers=HEADERS, verify=False, stream=True) as r:
        body = bytearray()
        kind = r.headers.get("Content-Type", "").lower()
        if not kind or re.search(r"text|html|xml|json|javascript", kind):
            for chunk in r.iter_content(16384):
                body += chunk
                if len(body) >= limit or time.monotonic() > deadline:
                    break
        return Page(url, r.url, r.status_code, r.headers, bytes(body[:limit]).decode("utf-8", "replace"))

def fetch(url):
    """Return a Page, or None if the server is unreachable."""
    for attempt in range(2):
        try:
            return download(url)
        except requests.exceptions.ConnectTimeout:
            return None                      # already waited; a retry would only double the scan time
        except (requests.RequestException, urllib3.exceptions.HTTPError, ValueError):
            if attempt == 0:
                time.sleep(1)                # DNS and resets often recover when many requests run at once
    return None


# --- CLASSIFYING ---
def visible_text(body):
    body = re.sub(r"(?s)<!--.*?-->", " ", body)
    body = re.sub(r"(?is)<(script|style|svg|noscript)\b.*?</\1\s*>", " ", body)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())

def page_title(body):
    match = re.search(r"(?is)<title[^>]*>(.*?)</title", body)
    return " ".join(html.unescape(match.group(1)).split()) if match else ""

def hits(rules, text):
    return [name for name, pattern in rules.items() if pattern.search(text)]

def anchors(page):
    body = re.sub(r"(?s)<!--.*?-->", " ", page.body)
    for href, label in re.findall(r"(?is)<a\b[^>]*?\bhref\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a", body):
        yield urljoin(page.final, html.unescape(href)), visible_text(label)

def is_listing(page):
    """Directory pages: known server formats, or a bare page that is nothing but links to its own folders."""
    if LISTING.search(page.body[:5000]):
        return True
    links = list(anchors(page))
    if not links or any(host_of(href) != host_of(page.final) for href, _ in links):
        return False
    return is_bare(page) and any(urlparse(href).path.endswith("/") or MEDIA_FILE.search(href) for href, _ in links)

def is_bare(page):
    """True if hardly any text is left once links, dates and sizes are removed."""
    rest = visible_text(re.sub(r"(?is)<a\b.*?</a\s*>", " ", page.body))
    rest = re.sub(r"\d[\d:/.-]*\s*(?:[ap]m|[kmgt]?b?)\b|&lt;dir&gt;|<dir>|[^\w]", "", rest, flags=re.I)
    return len(rest) < 40 and not re.search(r"<script[^>]+src", page.body, re.I)

def listing_entries(page):
    """URLs of the files and folders in a directory page."""
    base = urlparse(page.final).path
    entries = {}
    for href, _ in anchors(page):
        parsed = urlparse(href)
        if parsed.path.rstrip("/") and not parsed.query and host_of(href) == host_of(page.final) \
                and not base.startswith(parsed.path):
            entries.setdefault(requests.utils.unquote(parsed.path.rstrip("/").rsplit("/", 1)[-1]), href)
    return entries

def classify_listing(page):
    """An open directory is only interesting if it holds media rather than a website's own files."""
    names = list(listing_entries(page))
    useful = [n for n in names if not WEB_JUNK.match(n)]
    media = [n for n in useful if MEDIA_FILE.search(n) or MEDIA_FOLDER.search(n)]
    if len(names) - len(useful) > len(media):
        return JUNK, "web hosting folder"
    if media:
        return MEDIA, "open directory: " + ", ".join(media[:4])
    if useful:
        return UNSURE, "open directory: " + ", ".join(useful[:4])
    return JUNK, "empty directory"

def app_script(page):
    """Single-page apps have an empty body; their vocabulary is in the main script."""
    sources = re.findall(r"<script[^>]+src\s*=\s*[\"']?([^\"' >]+)", page.body, re.I)
    own = [urljoin(page.final, s) for s in sources]
    own = [s for s in own if host_of(s) == host_of(page.final)]
    main = [s for s in own if re.search(r"(?:main|index|app|bundle)[^/]*\.js", s)]
    if not main:
        return ""
    try:
        return download(main[0], MAX_SCRIPT_BYTES).body
    except (requests.RequestException, urllib3.exceptions.HTTPError, ValueError):
        return ""

def classify(page, get_script=app_script):
    """Return (group, reason) for a page that answered."""
    host, final_host = host_of(page.url), host_of(page.final)
    if host in ALWAYS_HIDE:
        return JUNK, "hidden by you"
    if host in ALWAYS_SHOW:
        return MEDIA, "added by you"

    body, title, text = page.body, page_title(page.body), visible_text(page.body)
    description = " ".join(re.findall(
        r"<meta[^>]+(?:name|property)=[\"'](?:og:)?description[\"'][^>]*content=[\"']([^\"']*)", body, re.I))
    name = f"{title} {final_host}"

    # 1. Things that are certainly not a usable media site
    if page.headers.get("X-Plex-Protocol"):
        return MEDIA, "Plex server"
    if in_domains(final_host, BLOCKED_DOMAINS):
        return JUNK, f"redirects to {final_host}"
    if re.match(r"ww\d+\.", final_host) or PARKED.search(body) or PARKED.search(text[:3000]):
        return JUNK, "parked or expired domain"
    if NETWORK_DENIED.search(text[:1000]):
        return JUNK, "blocked for your network"
    if SPAM.search(title):
        return JUNK, "gambling spam"
    if DEAD.search(title) or DEAD.search(text[:200]):
        return JUNK, "suspended or unfinished site"
    if DEFAULT_PAGE.search(title) or DEFAULT_PAGE.search(text[:200]):
        return JUNK, "blank web server"
    if ADMIN.search(title):
        return JUNK, "login or admin panel"
    if page.status in (401, 403, 503) and host == final_host and MEDIA_NAME.search(final_host):
        if CHALLENGE.search(title):
            return UNSURE, "behind a browser check"
        if page.status == 401:
            return UNSURE, "asks for a password"
    if page.status >= 400:
        return JUNK, f"error {page.status}"

    if not title and not text and re.search(r"\b_0x[0-9a-f]{4,}", body):
        return JUNK, "hidden ad redirect"

    # 2. Clear media signatures
    if is_listing(page):
        return classify_listing(page)
    shell = len(text) < 200
    if shell and (MEDIA_SERVER.search(body) or 'data-appversion="' in body or "/web/index.html" in page.final):
        return MEDIA, "Emby / Jellyfin server"

    # 3. Weigh media vocabulary against ISP vocabulary
    subject = f"{title} {description}"
    media_name = bool(MEDIA_NAME.search(name))
    isp_name = bool(ISP_NAME.search(title))
    words = hits(CATALOGUE, f"{subject} {text}")
    isp = hits(ISP_WORDS, f"{subject} {text}")
    if CHANNEL_PLAYER.search(body):
        words.append("player")

    linked = {host_of(url) for url in server_links(page)}
    if linked and len(text) < 400 and is_bare(page):
        return PORTAL, f"links to {len(linked)} server{'s' * (len(linked) > 1)}"
    if len(linked) >= 4 and len(isp) < 3 and len(words) < 6:
        return PORTAL, f"links to {len(linked)} servers"

    score = len(words) + (3 if media_name else 0) - 2 * len(isp) - (3 if isp_name else 0)
    if ARTICLES.search(title):
        return (UNSURE, "looks like articles about media") if media_name else (JUNK, "news or blog")
    if score >= 4 or (len(words) >= 6 and len(words) > len(isp)):
        return MEDIA, "media content: " + ", ".join(words[:5]) if words else "media site"
    if len(isp) >= 2 or (isp_name and not media_name):
        return JUNK, COMPANY

    if shell:
        in_script = hits(CATALOGUE, get_script(page))
        if len(in_script) >= 4 or (media_name and len(in_script) >= 2):
            return MEDIA, "media app: " + ", ".join(in_script[:5])
    if media_name or len(words) >= 2:
        return UNSURE, "media-like name" if media_name else "mentions " + ", ".join(words[:4])
    return JUNK, "no media content found"

def server_links(page):
    """Links on a page that look like they lead to other media servers."""
    found = []
    for href, label in anchors(page):
        url = normalize(href)
        if url and host_of(url) != host_of(page.final) and (
                PORTAL_LINK.search(f"{label} {host_of(url)}") or re.fullmatch(r"[\d.]+", host_of(url))):
            found.append(url)
    return found

def forward_target(page):
    """Address a tiny page passes the visitor on to by meta refresh, script or frame."""
    if len(visible_text(page.body)) > 200 or len(page.body) > 5000 or PARKED.search(page.body):
        return None
    match = re.search(
        r"<meta[^>]+http-equiv=[\"']?refresh[^>]+url\s*=\s*[\"']?([^\"'>\s]+)"
        r"|<i?frame[^>]+src\s*=\s*[\"']?([^\"'>\s]+)"
        r"|location(?:\.href)?\s*=\s*[\"']([^\"']+)[\"']"
        r"|location\.(?:replace|assign)\(\s*[\"']([^\"']+)[\"']", page.body, re.I)
    if not match:
        return None
    target = urljoin(page.final, html.unescape(next(filter(None, match.groups()))))
    return target if target.startswith("http") and target.rstrip("/") != page.final.rstrip("/") else None

def check_site(url):
    page = fetch(url)
    if page is None:
        return None
    target = forward_target(page) if page.status < 400 else None
    if target:
        followed = fetch(target)
        if followed and followed.status < 400:
            page = followed._replace(url=url)
    group, reason = classify(page)
    listing = is_listing(page)

    # Many servers show a single folder such as FILE; look inside to say what they hold
    if listing and group in (MEDIA, UNSURE):
        folders = [href for name, href in listing_entries(page).items()
                   if not WEB_JUNK.match(name) and not re.search(r"\.\w{2,4}$", name)]
        inside = fetch(folders[0]) if len(folders) == 1 else None
        if inside and inside.status == 200 and is_listing(inside):
            inner = classify_listing(inside)
            if inner[0] == MEDIA:
                group, reason = inner

    # Directory front pages look alike on different servers, so only compare the content of other pages
    text = visible_text(page.body)
    content = text if len(text) > 200 else page.body
    fingerprint = hash(content) if len(content) > 200 and not listing else None
    leads = server_links(page) if group != JUNK or reason == COMPANY else []
    return Result(url, group, reason, page_title(page.body), page.final, fingerprint, leads)

def merge_duplicates(results):
    """Drop entries that lead to the same page as an earlier one, and folders of a server already shown."""
    order = {MEDIA: 0, PORTAL: 1, UNSURE: 2, JUNK: 3}
    media_roots = {server_key(r.url) for r in results if r.group == MEDIA and is_root(r.url)}
    seen, unique = set(), []
    for result in sorted(results, key=lambda r: (order[r.group], len(r.url), r.url)):
        if not is_root(result.url) and server_key(root_of(result.url)) in media_roots:
            continue
        keys = {server_key(result.final), result.fingerprint} - {None}
        if not keys & seen:
            unique.append(result)
        seen |= keys
    return unique


# --- SCANNING ---
LABEL_WIDTH = 29

def paint(text, code):
    """Colour text in a real terminal, leave it plain in files and pipes."""
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() else text

def progressbar(label, done, total, found):
    if done < total and not sys.stdout.isatty():
        return
    width = 20
    filled = width * done // total
    bar = paint("█" * filled, 36) + paint("░" * (width - filled), 90)
    print(f"\r  {label:<{LABEL_WIDTH}}{bar} {done:>4}/{total:<4} {paint(f'{found} found', 32)} ", end="", flush=True)

def print_summary(counts, unreachable):
    rows = (
        (counts[MEDIA], "media servers", 32),
        (counts[PORTAL], "link pages (they list other servers)", 36),
        (counts[UNSURE], "not sure (worth a look)", 33),
        (counts[JUNK], "filtered out (not media)", 90),
        (unreachable, "did not respond", 90),
    )
    print("\n  Result, duplicates removed")
    for number, label, colour in rows:
        print(paint(f"  {number:>5}  {label}", colour))

def scan(label, links):
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as executor:
        futures = {executor.submit(check_site, link): link for link in links}
        for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
            try:
                result = future.result()
            except Exception as error:       # one odd page must not end the scan
                link = futures[future]
                result = Result(link, UNSURE, f"could not be analysed ({type(error).__name__})", "", link, None, [])
            if result:
                results.append(result)
            progressbar(label, done, len(futures), sum(r.group == MEDIA for r in results))
    print()
    return results

def site_of(host):
    """ftp8.circleftp.net -> circleftp.net"""
    parts = host.split(".")
    keep = 3 if len(parts) > 2 and parts[-2] in ("com", "net", "org", "gov", "edu", "co") else 2
    return host if re.fullmatch(r"[\d.]+", host) else ".".join(parts[-keep:])

def new_leads(results, checked, siblings_only):
    """Unlisted servers linked from the results: each one's front page plus its shortest linked folder.

    Links of links quickly drift to unrelated websites, so siblings_only accepts
    just bare IP addresses and other servers of the same site.
    """
    known_servers = {server_key(root_of(url)) for url in checked}
    by_server = {}
    for result in results:
        for url in result.leads:
            host = host_of(url)
            if siblings_only and not re.fullmatch(r"[\d.]+", host) and site_of(host) != site_of(host_of(result.final)):
                continue
            server = server_key(root_of(url))
            if server not in known_servers:
                by_server[server] = min(by_server.get(server, url), url, key=lambda u: (len(u), u))
    return sorted({url for lead in by_server.values() for url in (root_of(lead), lead)})

def curate(kind, update=True):
    print(paint(f"\n{kind} servers", 1))
    links, fresh = get_server_list(kind, update)
    if not links:
        print("  Nothing to check: the public pages and the saved list are both unavailable.")
        return []
    results = scan("Checking listed sites", links.values())
    reached = len(results)
    latest, checked = results, list(links.values())
    for step in range(DISCOVERY_ROUNDS):
        leads = new_leads(latest, checked, siblings_only=step > 0)
        if not leads:
            break
        latest = scan("Checking sites they link to" if step == 0 else "Checking related servers", leads)
        results = results + [r for r in latest if r.group == MEDIA]   # anything vaguer is mostly noise
        reached += len(latest)
        checked += leads
    unique = merge_duplicates(results)
    counts = {group: sum(r.group == group for r in unique) for group in (MEDIA, PORTAL, UNSURE, JUNK)}
    print_summary(counts, len(checked) - reached)
    if fresh:
        # Replace the fallback with today's public list plus the media servers found through links
        found = {server_key(r.url): r.url for r in unique if r.group == MEDIA}
        save_list(kind, {**found, **links})
    return unique


# --- REPORT ---
PAGE_SIZE = 20

CSS = """
:root {
    --bg: #0f1318; --line: #1f262e; --hover: #172029;
    --text: #e9edf1; --soft: #a9b4bf; --muted: #7d8995;
    --accent: #5cc8c2;
    --green: #7cc98f; --blue: #7fb2ee; --violet: #b79cee; --amber: #e6b566; --red: #dd8580;
    --head: 64px;
    /* 20 rows share whatever the header, toolbar, column titles and pager leave free */
    --row: clamp(22px, calc((100vh - var(--head) - 110px) / 20), 40px);
}
@media (max-height: 680px) { :root { --head: 48px; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
    font: 13px/1.3 "Segoe UI Variable Text", "Segoe UI", system-ui, Roboto, Arial, sans-serif; }
.container { max-width: 1200px; margin: 0 auto; padding: 0 20px; }
.top { position: sticky; top: 0; z-index: 2; background: var(--bg); }

header { display: flex; align-items: baseline; height: var(--head); padding-top: calc(var(--head) / 2 - 13px); white-space: nowrap; }
h1 { font-size: 20px; line-height: 26px; font-weight: 600; letter-spacing: -.3px; margin: 0; }
h1 span { font-weight: 300; color: var(--accent); }
.author { margin-left: 12px; color: var(--muted); }
.author b { font-weight: 600; color: var(--accent); }
.scanned { margin-left: auto; color: var(--muted); font-variant-numeric: tabular-nums; }

.toolbar { display: flex; align-items: center; gap: 24px; height: 44px; border-bottom: 1px solid var(--line); }
.buttons { display: flex; align-items: center; gap: 20px; }
.toolbar .buttons + .buttons { padding-left: 24px; border-left: 1px solid var(--line); }
button, input { font: inherit; color: var(--muted); background: none; border: 0; padding: 0; }
button { cursor: pointer; white-space: nowrap; transition: color .12s; }
button:hover:not(:disabled), button[aria-pressed="true"] { color: var(--text); }
button:focus-visible, a:focus-visible { outline: 1px solid var(--soft); outline-offset: 3px; border-radius: 2px; }
button:disabled { opacity: .4; cursor: default; }
button b { font-weight: 400; font-size: 11px; color: var(--muted); margin-left: 6px; font-variant-numeric: tabular-nums; }
.toolbar button { height: 44px; border-bottom: 1px solid transparent; margin-bottom: -1px; }
.toolbar [data-pick-kind] { --tint: var(--accent); }
.toolbar [data-pick-group="media"] { --tint: var(--green); } .toolbar [data-pick-group="portal"] { --tint: var(--blue); }
.toolbar [data-pick-group="unsure"] { --tint: var(--amber); } .toolbar [data-pick-group="junk"] { --tint: var(--red); }
.toolbar button b { color: var(--tint); }
.toolbar button[aria-pressed="true"] { color: var(--tint); }
.toolbar button[aria-pressed="true"]:not(:only-child) { border-bottom: 2px solid var(--tint); }
input { width: 180px; height: 28px; margin-left: auto; color: var(--text); text-align: right; outline: 0; }
input::placeholder { color: var(--muted); }
input:focus { border-bottom: 1px solid var(--accent); }

table { width: 100%; border-collapse: separate; border-spacing: 0; table-layout: fixed; }
th { position: sticky; top: calc(var(--head) + 44px); z-index: 1; height: 26px; padding: 0 12px; text-align: left;
    font-size: 11px; font-weight: 400; color: var(--muted); background: var(--bg); }
td { height: var(--row); padding: 0 12px; border-top: 1px solid var(--line); color: var(--muted);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
tbody tr { position: relative; }
tbody tr:hover { background: var(--hover); }
th.num, td.num { width: 40px; padding-left: 0; text-align: left; font-variant-numeric: tabular-nums; }
.name { width: 36%; } .address { width: 25%; } .type { width: 104px; }
td.name a { color: var(--text); text-decoration: none; }
td.name a::after { content: ""; position: absolute; inset: 0; }   /* the whole row is the link */
td.name a:visited { color: var(--soft); }
td.address { color: var(--accent); }
tr:hover td.name a { color: #fff; }
/* Colour tells the kinds of site apart at a glance */
.website { --tint: var(--blue); } .web-app { --tint: var(--violet); } .folders { --tint: var(--amber); }
.server { --tint: var(--green); } .links { --tint: var(--blue); }
td.type:not(:empty) { color: var(--tint); }
td.type:not(:empty)::before { content: ""; display: inline-block; width: 6px; height: 6px; margin-right: 8px;
    border-radius: 50%; background: var(--tint); vertical-align: 1px; }
#empty { padding: 48px; text-align: center; color: var(--muted); }

.pager { display: flex; align-items: center; gap: 24px; height: 40px; border-top: 1px solid var(--line); color: var(--muted); }
.pager #range { margin-right: auto; font-variant-numeric: tabular-nums; }
.pager .buttons { gap: 6px; }
.pager button { min-width: 24px; height: 28px; }
.pager button[aria-pressed="true"] { color: var(--accent); font-weight: 600; }
#all { color: var(--accent); }
[hidden] { display: none !important; }
@media (max-width: 760px) {
    .toolbar { overflow-x: auto; overflow-y: hidden; } .toolbar .buttons { gap: 16px; } input { width: 90px; }
    .type, .details, .scanned, #range { display: none; } .author { margin-left: auto; }
    .name { width: 50%; } .address { width: auto; } th.num, td.num { width: 32px; } .pager { justify-content: space-between; }
}
"""

SCRIPT = """
const SIZE = Number(document.body.dataset.pageSize);
const $ = id => document.getElementById(id);
const rows = [...document.querySelectorAll("tbody tr")];
const kindButtons = [...document.querySelectorAll("[data-pick-kind]")];
const groupButtons = [...document.querySelectorAll("[data-pick-group]")];
let kind = kindButtons[0].dataset.pickKind, group = "media", page = 1, all = false;

function pageButton(label, target, current) {
    const button = document.createElement("button");
    button.textContent = label;
    button.disabled = target < 1 || target > pages;
    if (current) button.setAttribute("aria-pressed", "true");
    button.onclick = () => { page = target; draw(); };
    return button;
}
let pages = 1;

function draw() {
    const words = $("search").value.toLowerCase().split(/\\s+/).filter(Boolean);
    const found = rows.filter(r => r.dataset.kind === kind && words.every(w => r.textContent.toLowerCase().includes(w)));
    const list = found.filter(r => r.dataset.group === group);
    pages = all ? 1 : Math.max(1, Math.ceil(list.length / SIZE));
    page = Math.min(page, pages);
    const start = all ? 0 : (page - 1) * SIZE;
    const shown = all ? list : list.slice(start, start + SIZE);

    rows.forEach(r => r.hidden = true);
    shown.forEach((r, i) => { r.hidden = false; r.cells[0].textContent = start + i + 1; });
    kindButtons.forEach(b => b.setAttribute("aria-pressed", b.dataset.pickKind === kind));
    groupButtons.forEach(b => {
        b.setAttribute("aria-pressed", b.dataset.pickGroup === group);
        b.querySelector("b").textContent = found.filter(r => r.dataset.group === b.dataset.pickGroup).length;
    });
    $("empty").hidden = list.length > 0;
    $("range").textContent = list.length ? `${start + 1}\\u2013${start + shown.length} of ${list.length}` : "";
    $("all").textContent = all ? `Show ${SIZE} per page` : "Show all";
    $("all").hidden = list.length <= SIZE;

    const near = [...new Set([1, page - 1, page, page + 1, pages])].filter(p => p >= 1 && p <= pages);
    if (pages <= 7) near.splice(0, near.length, ...Array.from({length: pages}, (_, i) => i + 1));
    const buttons = [];
    if (pages > 1) {
        buttons.push(pageButton("Previous", page - 1));
        near.forEach((p, i) => {
            if (i && p - near[i - 1] > 1) buttons.push("\\u2026");
            buttons.push(pageButton(p, p, p === page));
        });
        buttons.push(pageButton("Next", page + 1));
    }
    $("pages").replaceChildren(...buttons);
    scrollTo(0, 0);
}
kindButtons.forEach(b => b.onclick = () => { kind = b.dataset.pickKind; page = 1; draw(); });
groupButtons.forEach(b => b.onclick = () => { group = b.dataset.pickGroup; page = 1; draw(); });
$("search").oninput = () => { page = 1; draw(); };
$("all").onclick = () => { all = !all; page = 1; draw(); };
addEventListener("keydown", e => {
    if (e.target === $("search") || e.ctrlKey || e.altKey || e.metaKey) return;
    if (e.key === "ArrowRight" && page < pages) { page++; draw(); }
    if (e.key === "ArrowLeft" && page > 1) { page--; draw(); }
});
draw();
"""

GROUP_LABELS = ((MEDIA, "Media servers"), (PORTAL, "Link pages"), (UNSURE, "Not sure"), (JUNK, "Filtered out"))
GENERIC_TITLE = rx(r"^(?:app|home|index|loading|server|untitled|welcome)?[ .!]*$")
TYPE_LABELS = {"open directory": "Folders", "media content": "Website", "media app": "Web app"}

def render_row(kind, result):
    address = re.sub(r"^https?://", "", result.url)
    # Directory servers and many apps have a meaningless title, so the address is the better name
    generic = GENERIC_TITLE.match(result.title) or LISTING.search(f"<title>{result.title}")
    name = host_of(result.url) if generic else result.title
    prefix, _, rest = result.reason.partition(": ")
    if prefix in TYPE_LABELS and rest:
        label, details = TYPE_LABELS[prefix], rest
    else:
        label = {MEDIA: "Server", PORTAL: "Links"}.get(result.group, "")
        details = result.reason
    name, address, details, url = (html.escape(v, quote=True) for v in (name, address, details, result.url))
    return (f'<tr data-kind="{kind}" data-group="{result.group}"><td class="num"></td>'
            f'<td class="name" title="{name}"><a href="{url}" target="_blank" rel="noopener noreferrer">{name}</a></td>'
            f'<td class="address">{address}</td><td class="type {label.lower().replace(' ', '-')}">{label}</td>'
            f'<td class="details" title="{details}">{details}</td></tr>')

def write_report(path, sections):
    now = datetime.now()
    rows = []
    for kind, results in sections.items():
        junk_last = sorted(results, key=lambda r: (r.group == JUNK, r.reason if r.group == JUNK else ""))
        rows += [render_row(kind, result) for result in junk_last]
    kinds = "".join(f'<button data-pick-kind="{kind}">{kind}</button>' for kind in sections)
    groups = "".join(f'<button data-pick-group="{group}">{label}<b></b></button>' for group, label in GROUP_LABELS)
    body = "\n".join(rows)
    path.write_text(f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BDIX Curator</title>
<style>{CSS}</style>
</head>
<body data-page-size="{PAGE_SIZE}">
<div class="container">
<div class="top">
<header><h1>BDIX <span>Curator</span></h1><div class="author">by <b>Shibly</b></div>
<div class="scanned">{now:%d %b %Y, %I:%M %p}</div></header>
<div class="toolbar"><div class="buttons">{kinds}</div><div class="buttons">{groups}</div>
<input id="search" type="search" placeholder="Search" aria-label="Search sites"></div>
</div>
<table>
<thead><tr><th class="num">#</th><th class="name">Name</th><th class="address">Address</th>
<th class="type">Type</th><th class="details">Details</th></tr></thead>
<tbody>
{body}
</tbody>
</table>
<div id="empty" hidden>Nothing here</div>
<div class="pager"><span id="range"></span><span id="pages" class="buttons"></span><button id="all">Show all</button></div>
</div>
<script>{SCRIPT}</script>
</body>
</html>
""", encoding="utf-8")


# --- APP ---
def ask_kinds():
    choices = {"1": ["FTP"], "2": ["LiveTV"], "3": ["FTP", "LiveTV"], "4": []}
    line = "█" * 44
    print(f"{line}\n█{' ' * 42}█\n█{'BDIX Curator by Shibly':^42}█\n█{' ' * 42}█\n{line}\n")
    print(" 1. Get working FTP server list\n 2. Get working LiveTV server list\n 3. Get both\n 4. Exit\n")
    while True:
        try:
            choice = input("Choice: ").strip()
        except EOFError:
            return []
        if choice in choices:
            return choices[choice]
        print("Enter 1, 2, 3 or 4.")

def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")   # older consoles cannot print █

    if os.name == "nt":
        os.system("")   # turns on colour support in the classic Windows console

    parser = argparse.ArgumentParser(description="Find BDIX media servers reachable from this connection.")
    parser.add_argument("kinds", nargs="*", metavar="LIST", help="FTP and/or LiveTV (default: show the menu)")
    parser.add_argument("--output", type=Path, default=app_dir() / "workingsites.html", help="report file")
    parser.add_argument("--no-update", action="store_true", help="use the saved lists instead of the public pages")
    parser.add_argument("--no-open", action="store_true", help="do not open the report")
    args = parser.parse_args()
    unknown = set(args.kinds) - set(SOURCES)
    if unknown:
        parser.error(f"unknown list: {', '.join(sorted(unknown))} (use FTP or LiveTV)")

    kinds = args.kinds or ask_kinds()
    if not kinds:
        return
    sections = {kind: curate(kind, not args.no_update) for kind in kinds}
    write_report(args.output, sections)
    print(f"\nReport saved to {args.output}")
    if not args.no_open:
        webbrowser.open(args.output.resolve().as_uri())

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
