from datetime import datetime
import requests
import time
import re
import webbrowser
import os
import sys
import concurrent.futures
from urllib.parse import urlparse # Added for better URL filtering

FTPurls = [
    "https://sites.google.com/view/bdixftpserverlist/media-ftp-servers", 
    "http://ftp.com.bd/ftp-server/movieserver.html",
]
LiveTVurls = [
    "https://sites.google.com/view/bdixftpserverlist/live-tv-servers", 
    "http://ftp.com.bd/ftp-server/livetv.html",
]

# --- CONFIGURATION FOR FILTERING ---
# Domains containing these words will be removed
BLOCKED_KEYWORDS = [
    "google", "facebook", "youtube", "twitter", "instagram", "tiktok",
    "whatsapp", "gstatic", "cloudflare", "jsdelivr", "bootstrapcdn", 
    "amazon", "microsoft", "yahoo", "bing", "visitor", "counter", 
    "doubleclick", "adservice", "blogger", "blogspot", "wordpress", 
    "github", "medium", "w3schools"
]

# Extensions to strictly ignore (though the Path rule catches most)
IGNORED_EXTENSIONS = (
    '.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.svg', 
    '.ico', '.woff', '.woff2', '.ttf', '.json', '.xml', '.mp4'
)

def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

# --- HEADER FUNCTION ---
def header():
    now = datetime.now()
    date_str = now.strftime("%d %b %Y")
    time_str = now.strftime("%I:%M %p")

    with open("workingsites.html", 'w', encoding='utf-8') as f:
        f.write(f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>BDIX Curator</title>
    <style>
        :root {{
            --bg: #121212;
            --surface: #1e1e1e;
            --surface-hover: #2a2a2a;
            --border: #333;
            --text: #e0e0e0;
            --text-muted: #888;
            --accent: #00e5ff;
        }}

        body {{
            background-color: var(--bg);
            color: var(--text);
            font-family: 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            font-size: 13px;
            margin: 0;
            padding: 30px 20px;
        }}

        .container {{
            max-width: 800px;
            margin: 0 auto;
        }}

        /* --- CENTERED HEADER STYLING --- */
        header {{
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            margin-bottom: 30px;
            text-align: center;
        }}

        h1 {{
            font-size: 2.2em;
            font-weight: 800;
            letter-spacing: 3px;
            margin: 0 0 5px 0;
            color: var(--text);
            text-transform: uppercase;
            text-shadow: 0 0 15px rgba(0, 229, 255, 0.15);
        }}
        
        h1 span {{ color: var(--accent); }}

        .subtitle {{
            font-family: monospace;
            color: var(--text-muted);
            font-size: 1em;
            margin-bottom: 15px;
        }}

        .meta-pill {{
            background: var(--surface);
            border: 1px solid var(--border);
            padding: 5px 15px;
            border-radius: 50px;
            font-family: 'Consolas', monospace;
            font-size: 0.85em;
            color: var(--accent);
            display: inline-flex;
            gap: 15px;
        }}

        /* --- COLLAPSIBLE SECTIONS --- */
        details {{
            background: var(--surface);
            border-radius: 6px;
            overflow: hidden;
            margin-bottom: 15px;
            border: 1px solid var(--border);
        }}

        summary {{
            padding: 10px 15px;
            cursor: pointer;
            background: var(--surface);
            font-weight: 600;
            font-size: 1.05em;
            user-select: none;
            display: flex;
            align-items: center;
            justify-content: space-between;
            transition: background 0.2s;
            color: #fff;
        }}

        details[open] summary {{
            background: var(--surface-hover);
            border-bottom: 1px solid var(--border);
            color: var(--accent);
        }}

        summary:hover {{ background: #2a2a2a; }}
        
        summary::after {{
            content: '▼';
            font-size: 0.7em;
            color: var(--text-muted);
            transition: transform 0.2s;
        }}
        
        details[open] summary::after {{ transform: rotate(180deg); }}
        summary::-webkit-details-marker {{ display: none; }}

        /* --- COMPACT LIST STYLING --- */
        ul {{ list-style: none; padding: 0; margin: 0; }}

        li {{ border-bottom: 1px solid #252525; }}
        li:last-child {{ border-bottom: none; }}

        .row-link {{
            display: flex;
            align-items: center;
            padding: 6px 12px;
            text-decoration: none;
            color: var(--text);
            transition: all 0.1s;
            font-family: 'Consolas', monospace;
        }}

        .row-link:hover {{
            background-color: var(--surface-hover);
            padding-left: 16px;
            color: #fff;
        }}

        .serial {{
            color: var(--text-muted);
            width: 35px;
            flex-shrink: 0;
            font-size: 0.9em;
            opacity: 0.7;
        }}

        .url {{ word-break: break-all; font-size: 1.05em; }}
        
        .header-count {{
            font-weight: normal;
            font-family: 'Consolas', monospace;
            opacity: 0.7;
            margin-left: 5px;
            font-size: 0.9em;
        }}

        /* Scrollbar */
        ::-webkit-scrollbar {{ width: 8px; }}
        ::-webkit-scrollbar-track {{ background: var(--bg); }}
        ::-webkit-scrollbar-thumb {{ background: #333; border-radius: 4px; }}
    </style>
</head>
<body>
<div class="container">
    <header>
        <h1>BDIX <span>CURATOR</span></h1>
        <div class="subtitle">Made by Shibly</div>
        <div class="meta-pill">
            <span>📅 {date_str}</span>
            <span style="color: #444">|</span>
            <span>⏰ {time_str}</span>
        </div>
    </header>
""")

# --- HELPER FUNCTIONS ---
def extract_links_from_text(text):
    # Regex captures standard URLs
    url_pattern = r'https?://[^\s<>"]+'
    sourcelinks = re.findall(url_pattern, text)
    return sourcelinks

def clean_link_list(links):
    cleaned_set = set()
    
    for link in links:
        # Basic cleanup
        link = link.strip().rstrip('/').replace("'", "").replace(",", "")
        
        try:
            parsed = urlparse(link)
            domain = parsed.netloc.lower()
            path = parsed.path
            query = parsed.query

            # FILTER 1: Block List (Tech giants/CDNs)
            if any(keyword in domain for keyword in BLOCKED_KEYWORDS):
                continue
                
            # FILTER 2: No Paths ("Second Slash" Rule)
            # If path exists and is not just "/", it's a subpage/file -> Reject
            if path and path != "/":
                continue
                
            # FILTER 3: No Query Parameters (e.g., ?id=123)
            if query:
                continue
                
            # FILTER 4: Extension Check (Redundant due to Filter 2, but safe)
            if link.lower().endswith(IGNORED_EXTENSIONS):
                continue

            # If it passes, add standard root format
            # Ensure strictly root (e.g., http://example.com)
            root_url = f"{parsed.scheme}://{parsed.netloc}"
            cleaned_set.add(root_url)

        except Exception:
            continue
            
    return cleaned_set

def getServerList(urls, type):
    print(f"Updating {type} server list... ", end="")
    file_path = resource_path(f'{type}source.txt')
    old_links = set()
    try:
        if os.path.exists(file_path):
            with open(file_path, 'r', encoding='utf-8') as file:
                file_content = file.read()
                old_links = clean_link_list(extract_links_from_text(file_content))
    except Exception:
        pass
    web_content = ""
    updated_from_web = False
    for url in urls:
        try:
            requests.head(url, timeout=2.5)
            response = requests.get(url, timeout=5)
            if response.status_code == 200:
                updated_from_web = True
                web_content += response.text
        except:
            pass
    
    web_links = clean_link_list(extract_links_from_text(web_content))
    final_links = old_links.union(web_links)
    
    # Sort for consistent saving
    final_sorted = sorted(list(final_links))
    
    added_count = len(final_links - old_links)
    
    try:
        with open(file_path, 'w', encoding='utf-8') as file:
            for link in final_sorted:
                file.write(link + "\n")
    except Exception as e:
        print(f"Error saving file: {e}")
        
    if updated_from_web:
        if added_count > 0:
            print(f"Updated✅ (Added: {added_count})")
        else:
            print(f"Updated✅ (No changes)")
    else:
        print("Update failed (Using local cache)❌")
        
    return final_sorted

def progressbar(progress, total, success):
    percent = 70*(progress/float(total))
    bar = chr(9608)*int(percent) + '-' * (70-int(percent))
    print(f"\r|{bar}| {(percent*100/70):.2f}%   🔴 {progress-success} 🟢 {success}", end="\r")

def check_site(site):
    try:
        headers = {'Connection': 'close', 'User-Agent': 'Mozilla/5.0'}
        # Reduced timeout slightly for faster skipping of bad IPs
        response = requests.head(site, timeout=0.6, headers=headers)
        if response.status_code == 200:
            return site
    except:
        return None
    return None

def curate(urls, type, equalsigns):
    links = getServerList(urls, type)
    size = len(links)
    print(f"Total {size} potential servers found.")
    print(f"Curating working {type} servers...\n\n")
    
    working_sites = []
    processed_count = 0
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as executor:
        future_to_url = {executor.submit(check_site, site): site for site in links}
        
        for future in concurrent.futures.as_completed(future_to_url):
            processed_count += 1
            result = future.result()
            if result:
                working_sites.append(result)
            progressbar(processed_count, size, len(working_sites))

    with open("workingsites.html", 'a', encoding='utf-8') as f:
        f.write(f'''
    <details open>
        <summary>
            <span>{type} <span class="header-count">({len(working_sites)})</span></span>
        </summary>
        <ul>
''')
        
        for i, site in enumerate(working_sites, 1):
            f.write(f'''
            <li>
                <a href="{site}" target="_blank" class="row-link">
                    <span class="serial">{i:02d}.</span>
                    <span class="url">{site}</span>
                </a>
            </li>
''')
        
        f.write('        </ul>\n    </details>\n')

def app():
    valid = True
    while(True):
        print(
            chr(9608)*44+"\n"+
            chr(9608)+" "*42+chr(9608)+"\n"+
            chr(9608)+" "*10+"BDIX Curator by Shibly"+" "*10+chr(9608)+"\n"+
            chr(9608)+" "*42+chr(9608)+"\n"+
            chr(9608)*44+"\n"   
        )

        print(" 1. Get working FTP server list")
        print(" 2. Get working LiveTV server list")
        print(" 3. Get both")
        print(" 4. Exit\n\n")
        
        if not valid:
            print("[Enter a valid choice]\n\n")

        try:
            choice = int(input())
            os.system("cls" if os.name == 'nt' else 'clear')
            header()
            if choice == 1:
                curate(FTPurls, "FTP", 7)
            elif choice == 2:
                curate(LiveTVurls, "LiveTV", 10)
            elif choice == 3:
                curate(FTPurls, "FTP", 7)
                print("\n"*3)
                curate(LiveTVurls, "LiveTV", 10)
            elif choice == 4:
                return
            
            with open("workingsites.html", 'a') as f:
                f.write("</div></body></html>")
                
            print("\n\n\nCompleted. Opening results...")
            webbrowser.open('workingsites.html')
            return
        except ValueError:
                os.system("cls" if os.name == 'nt' else 'clear')
                valid = False
                continue

if __name__ == "__main__":
    app()