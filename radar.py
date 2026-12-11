"""Job Radar: find new 'AI automation for a business' jobs every morning (see profile.md).
Free public sources only, no logins. New postings are checked by Claude against profile.md.
Usage: python radar.py [--dry]   (--dry: no Telegram, no note)"""
import html, json, os, re, subprocess, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
SEEN, JOBS = os.path.join(DATA, "seen.json"), os.path.join(DATA, "jobs.json")
NOTE = os.environ.get("RADAR_NOTE", "")          # Obsidian note path (set on the Mini)
DRY = "--dry" in sys.argv
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
TODAY = datetime.now().strftime("%Y-%m-%d")

TITLE_OK = re.compile(r"\bAI\b|automation|automate|workflow|no[- ]?code|low[- ]?code|n8n|zapier|business (technology|systems|applications)|"
                      r"systems analyst|operations (technology|systems|analyst)|biz ?ops|rev ?ops|digital transformation|"
                      r"process improvement|internal tools|enablement|chief of staff|founder.?s associate|ceo.?s associate|generalist|strategy (&|and) op|technology intern|IT intern|integration specialist|implementation specialist|"
                      r"solutions (specialist|associate)|innovation|transformation|technology coordinator|systems coordinator|"
                      r"operations (associate|coordinator)|prompt|agentic|agents?\b|"
                      r"executive (assistant|associate)|assistant to (the )?(ceo|founder|president|coo)|founder|founding (operations|ops|generalist|associate|team member|chief)|ceo office|office of the ceo|"
                      r"business operations|special projects|operations (generalist|specialist)|strategy (&|and) operations|bizops|"
                      r"\bAI (consultant|strategist|implementation|solutions|deployment)|automation consultant|deployment strategist|"
                      r"forward deployed (analyst|strategist|associate|operator|specialist)|growth (associate|generalist|operations|operator)|\boperator\b", re.I)
# Broader titles count when the listing itself says the job is AI/automation work.
TITLE_WIDE = re.compile(r"analyst|associate|coordinator|specialist|intern|assistant|operations|generalist|project|technolog|digital|junior|entry", re.I)
AI_TEXT = re.compile(r"\bAI\b|artificial intelligence|automat|ChatGPT|Claude|LLM|Zapier|n8n|Make\.com|Power Automate|prompt", re.I)
def title_ok(j):
    if TITLE_BAD.search(j["title"]): return False
    return bool(TITLE_OK.search(j["title"]) or (TITLE_WIDE.search(j["title"]) and len(AI_TEXT.findall(j.get("desc", ""))) >= 2))
TITLE_BAD = re.compile(r"\b(senior|sr\.?|staff(?<!chief of staff)|principal|director|head of|vp|vice president|chief(?! of staff))\b|tutor|teach|trainer|annotat|"
                       r"label|writer|writing|expert|coach|instructor|research scientist|machine learning engineer|ml engineer|"
                       r"software engineer|backend|frontend|full[- ]?stack|devops|sales (rep|executive)|account executive|"
                       r"nurse|physician|attorney|driver|\bAI engineer|solutions engineer|data scien|cyber|security engineer|\bcrm\b|salesforce|hubspot|dynamics|rev ?ops|revenue op|marketing automation|servicenow|uipath|\bepic\b", re.I)

def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US"})
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")

def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()

def job(source, jid, title, company, location, url, posted="", pay="", desc=""):
    return {"key": f"{source}:{jid}", "source": source, "title": clean(title), "company": clean(company),
            "location": clean(location), "url": url, "posted": (posted or "")[:10], "pay": clean(pay), "desc": clean(desc)[:900]}

# ---------- sources ----------
LI_ALL = ["AI automation", "AI operations", "AI implementation", "automation specialist", "business technology", "AI intern",
          "AI enablement", "AI analyst", "business systems analyst", "workflow automation", "AI specialist", "AI associate",
          "founder's associate", "chief of staff", "executive assistant AI", "operations associate", "business operations", "AI assistant",
          "AI agency", "AI automation agency", "AI consultant", "automation consultant", "forward deployed strategist", "growth operations"]
_d = (datetime.now().timetuple().tm_yday * 2 + (datetime.now().hour >= 12)) % 8
LI_QUERIES = LI_ALL[_d * 3:_d * 3 + 3]          # 3 per run, rotating each run (searches cover the past week); fewer = fewer 429s
def linkedin():
    out, blocked = [], 0
    for q in LI_QUERIES:
        for loc, extra in (("United States", "&f_E=1%2C2"), ("United States", "&f_WT=2&f_E=1%2C2"), ("Eugene, Oregon", "&distance=25"), ("Portland, Oregon", "&distance=25")):
            url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=" + urllib.parse.quote(q)
                   + "&location=" + urllib.parse.quote(loc) + "&f_TPR=r604800" + extra)
            try:
                t = get(url)
            except Exception as e:
                print("linkedin skip", q, loc, e)
                blocked += "429" in str(e)
                if blocked >= 2: print("linkedin: rate-limited, stopping for today"); return out
                time.sleep(20); continue
            for card in t.split('<li>')[1:]:
                jid = re.search(r"jobPosting:(\d+)", card) or re.search(r"jobs/view/[^\"]*?-(\d+)\?", card)
                ti, co = re.search(r'base-search-card__title">([^<]*)', card), re.search(r'base-search-card__subtitle">([\s\S]*?)</h4>', card)
                lo, dt = re.search(r'job-search-card__location">([^<]*)', card), re.search(r'datetime="([^"]+)"', card)
                if not (jid and ti): continue
                out.append(job("LinkedIn", jid.group(1), ti.group(1), co.group(1) if co else "", lo.group(1) if lo else "",
                               f"https://www.linkedin.com/jobs/view/{jid.group(1)}", dt.group(1) if dt else ""))
            time.sleep(25)
    return out

def remotive():
    out = []
    for q in ("automation", "AI operations", "no-code", "business systems"):
        d = json.loads(get("https://remotive.com/api/remote-jobs?limit=100&search=" + urllib.parse.quote(q)))
        for j in d.get("jobs", []):
            out.append(job("Remotive", j["id"], j["title"], j["company_name"], j.get("candidate_required_location", ""),
                           j["url"], j.get("publication_date", ""), j.get("salary", ""), j.get("description", "")))
    return out

def remoteok():
    d = json.loads(get("https://remoteok.com/api"))
    return [job("RemoteOK", j["id"], j.get("position", ""), j.get("company", ""), j.get("location", ""), j.get("url", ""),
                j.get("date", ""), "", j.get("description", "")) for j in d if isinstance(j, dict) and j.get("id")]

def himalayas():
    out = []
    for q in ("AI automation", "automation specialist", "AI operations", "business systems"):
        d = json.loads(get("https://himalayas.app/jobs/api/search?q=" + urllib.parse.quote(q)))
        for j in d.get("jobs", []):
            out.append(job("Himalayas", j.get("guid") or j.get("applicationLink"), j.get("title", ""), j.get("companyName", ""),
                           ", ".join(j.get("locationRestrictions") or []) or "Remote", j.get("applicationLink") or j.get("guid", ""),
                           datetime.fromtimestamp(j["pubDate"], timezone.utc).strftime("%Y-%m-%d") if j.get("pubDate") else "",
                           "", j.get("excerpt", "")))
    return out

def jobicy():
    out = []
    for tag in ("automation", "ai", "no-code"):
        d = json.loads(get(f"https://jobicy.com/api/v2/remote-jobs?count=50&tag={tag}"))
        for j in d.get("jobs", []):
            out.append(job("Jobicy", j["id"], j.get("jobTitle", ""), j.get("companyName", ""), j.get("jobGeo", ""), j.get("url", ""),
                           j.get("pubDate", ""), "", j.get("jobExcerpt", "")))
    return out

YC_ROLES = ("operations", "operations/remote", "product", "product/remote", "sales", "sales/remote", "marketing", "marketing/remote")
def yc():
    """YC's public job board (ycombinator.com/jobs), business-side roles, US and remote."""
    out, seen = [], set()
    for slug in YC_ROLES:
        try: t = get(f"https://www.ycombinator.com/jobs/role/{slug}")
        except Exception as e: print("yc skip", slug, e); continue
        m = re.search(r'data-page="([^"]+)"', t)
        for p in (json.loads(html.unescape(m.group(1)))["props"].get("jobPostings", []) if m else []):
            if p["id"] in seen: continue
            seen.add(p["id"])
            extra = " | ".join(str(x) for x in (p.get("type"), p.get("minExperience"), p.get("minSchoolYear"), ", ".join(p.get("skills") or [])) if x)
            out.append(job("YC", p["id"], p["title"], f"{p['companyName']} (YC {p.get('companyBatchName', '')})", p.get("location", ""),
                           "https://www.ycombinator.com" + p["url"], p.get("createdAt", ""), p.get("salaryRange", ""),
                           (p.get("companyOneLiner") or "") + " | " + extra))
        time.sleep(2)
    return out

YC_SKIP_ROLES = ("eng", "design", "science")
def yc_companies():
    """Every YC company that's hiring (public yc-oss list), ~80 per run in rotation, so startup ops / founder-side
    roles beyond the capped role pages get seen. Business-side roles only."""
    try: cos = json.loads(get("https://yc-oss.github.io/api/companies/hiring.json"))
    except Exception as e: print("yc companies list failed:", e); return []
    cos = [c for c in cos if re.search(r"United States|USA|Remote|, CA|, NY|, WA|, OR|, TX|, MA|^$", c.get("all_locations") or "")]
    cos.sort(key=lambda c: c["id"])
    n = max(1, -(-len(cos) // 80))
    i = (datetime.now().timetuple().tm_yday * 2 + (datetime.now().hour >= 12)) % n
    out = []
    for c in cos[i * 80:(i + 1) * 80]:
        try: t = get(f"https://www.ycombinator.com/companies/{c['slug']}/jobs")
        except Exception as e:
            if "429" in str(e): print("yc companies: rate-limited, stopping"); break
            continue
        m = re.search(r'data-page="([^"]+)"', t)
        for p in (json.loads(html.unescape(m.group(1)))["props"].get("jobPostings", []) if m else []):
            if p.get("role") in YC_SKIP_ROLES: continue
            extra = " | ".join(str(x) for x in (p.get("type"), p.get("minExperience"), p.get("minSchoolYear"), ", ".join(p.get("skills") or [])) if x)
            out.append(job("YC", p["id"], p["title"], f"{p['companyName']} (YC {p.get('companyBatchName', '')})", p.get("location", ""),
                           "https://www.ycombinator.com" + p["url"], p.get("createdAt", ""), p.get("salaryRange", ""),
                           (p.get("companyOneLiner") or "") + " | " + extra))
        time.sleep(2.5)
    return out

def hn():
    """This month's 'Who is hiring' comments that mention AI + automation for operations."""
    s = json.loads(get("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=5"))
    story = next((h for h in s["hits"] if "who is hiring" in h["title"].lower()), None)
    if not story: return []
    out, page = [], 0
    while page < 10:
        d = json.loads(get(f"https://hn.algolia.com/api/v1/search?tags=comment,story_{story['objectID']}&hitsPerPage=200&page={page}"))
        for c in d["hits"]:
            txt = clean(c.get("comment_text", ""))
            if re.search(r"\bAI\b", txt) and re.search(r"automation|workflow|operations|no-code|internal tools", txt, re.I):
                first = txt.split("|")
                if len(first) < 2: continue
                out.append(job("Hacker News", c["objectID"], " | ".join(x.strip() for x in first[1:3])[:140], first[0][:60],
                               first[2][:80] if len(first) > 2 else "", f"https://news.ycombinator.com/item?id={c['objectID']}",
                               c.get("created_at", ""), "", txt))
        page += 1
        if page >= d.get("nbPages", 0): break
    return out

def workable():
    out = []
    for q in ("AI automation", "automation specialist", "AI operations", "business systems", "AI implementation", "AI intern",
              "AI analyst", "AI associate", "AI specialist", "junior", "entry level", "operations analyst", "AI coordinator",
              "founder's associate", "chief of staff", "executive assistant", "operations associate", "business operations",
              "AI consultant", "automation consultant", "AI agency", "growth operations"):
        tok = ""
        for _ in range(3):
            d = json.loads(get("https://jobs.workable.com/api/v1/jobs?location=United%20States&query=" + urllib.parse.quote(q)
                               + (f"&pageToken={tok}" if tok else "")))
            for j in d.get("jobs", []):
                loc = ", ".join(x for x in (j.get("locations") or []) if x != "TELECOMMUTE")
                if "TELECOMMUTE" in (j.get("locations") or []): loc = "Remote, " + loc
                out.append(job("Workable", j["id"], j.get("title", ""), j.get("company", {}).get("title", "") if isinstance(j.get("company"), dict)
                               else (j.get("department") or ""), loc, j.get("url", ""), j.get("created", ""), "",
                               (j.get("description") or "") + " " + (j.get("requirementsSection") or "")))
            tok = d.get("nextPageToken")
            if not tok: break
            time.sleep(2)
    return out

def workingnomads():
    d = json.loads(get("https://www.workingnomads.com/api/exposed_jobs/"))
    return [job("Working Nomads", j["url"], j["title"], j.get("company_name", ""), j.get("location", ""), j["url"],
                j.get("pub_date", ""), "", j.get("description", "")) for j in d]

SOURCES = [linkedin, workable, remotive, remoteok, himalayas, jobicy, workingnomads, yc, hn]

# ---------- judging ----------
def judge(cands):
    """Ask Claude (headless, no tools) to rate each posting against profile.md. Returns {key: {...}}."""
    profile = open(os.path.join(BASE, "profile.md")).read()
    res = {}
    for i in range(0, len(cands), 20):
        batch = [{"key": c["key"], "title": c["title"], "company": c["company"], "location": c["location"], "pay": c["pay"],
                  "text": c["desc"][:1500]} for c in cands[i:i + 20]]
        prompt = (profile + "\n\nRate each job posting below for fit with this target job. Be strict: only rate 7+ when the job is "
                  "mostly about using AI/automation/business systems to improve how a company works, AND an entry-level "
                  "business student who builds with AI could realistically get it. HARD RULE: if the text asks for 3+ years of experience or is mid-level or above, "
                  "or 3+ years of corporate experience in that exact field, or managing a team, fit is at most 3.\n"
                  'Reply with ONLY a JSON array: [{"key": "...", "fit": 1-10, "level": "intern|entry|mid|senior", '
                  '"remote": true/false, "why": "one short plain sentence on the fit"}]\n\nJOBS:\n' + json.dumps(batch, ensure_ascii=False))
        claude = os.path.expanduser("~/.local/bin/claude")
        cmd = [claude if os.path.exists(claude) else "claude", "-p", "--model", "sonnet", "--no-session-persistence",
               "--output-format", "json", "--disallowedTools", "Bash,Edit,Write,Read,WebFetch,WebSearch,Glob,Grep,Task"]
        work = os.path.join(DATA, ".judge-cwd"); os.makedirs(work, exist_ok=True)
        try:
            r = subprocess.run(cmd, input=prompt, cwd=work, capture_output=True, text=True, timeout=600)
            text = json.loads(r.stdout).get("result", "")
            arr = json.loads(re.search(r"\[[\s\S]*\]", text).group(0))
            for a in arr: res[a["key"]] = a
        except Exception as e:
            print("judge batch failed:", e, (r.stderr if 'r' in dir() else "")[:200])
    return res

# ---------- output ----------
def tg(text):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if DRY or not tok or not chat: print("--- message ---\n" + text); return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
    urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=data), timeout=30)

def write_note(jobs, stats):
    if DRY or not NOTE: return
    os.makedirs(os.path.dirname(NOTE), exist_ok=True)
    live = sorted(jobs, key=lambda j: (j["first_seen"], j["fit"]), reverse=True)
    L = ["# AI Automation Jobs", "", f"*Updated {datetime.now().strftime('%Y-%m-%d %H:%M')} by Job Radar on the Mac Mini. "
         "Written automatically every morning: don't edit by hand.*", "",
         f"Today: checked {stats['found']} postings, {stats['new']} new, {stats['kept']} new matches, {stats['maybe']} new maybes.", "",
         "## Strong matches (fit 7+, texted)", "", "| Found | Fit | Job | Company | Where | Level | Why |", "|---|---|---|---|---|---|---|"]
    def row(j):
        return (f"| {j['first_seen']} | {j['fit']} | [{j['title'].replace('|', '/')}]({j['url']}) | {j['company'].replace('|', '/')} | "
                f"{(j['location'] or '').replace('|', '/')[:40]} | {j['level']} | {j['why'].replace('|', '/')} |")
    L += [row(j) for j in live if j["fit"] >= 7][:150]
    L += ["", "## Maybes (fit 5-6, close but something's off)", "", "| Found | Fit | Job | Company | Where | Level | Why |", "|---|---|---|---|---|---|---|"]
    L += [row(j) for j in live if j["fit"] < 7][:150]
    L += ["", "Sources: LinkedIn public listings, Workable, Working Nomads, YC startups, Hacker News 'Who is hiring', Remotive, RemoteOK, Himalayas, Jobicy.",
          "Not covered: Handshake (needs your login), Indeed (blocks bots). Check those by hand now and then."]
    open(NOTE, "w").write("\n".join(L) + "\n")

def main():
    seen = json.load(open(SEEN)) if os.path.exists(SEEN) else {}
    jobs = json.load(open(JOBS)) if os.path.exists(JOBS) else []
    first_run = not seen
    found, errors = [], []
    for src in SOURCES:
        try:
            got = src(); found += got; print(f"{src.__name__}: {len(got)}")
        except Exception as e:
            errors.append(src.__name__); print(f"{src.__name__} FAILED: {e}")
    names = {re.sub(r"\W+", "", (j["title"] + j["company"]).lower()) for j in jobs}
    new, cands = [], []
    for j in found:
        if j["key"] in seen: continue
        seen[j["key"]] = TODAY; new.append(j)
        sig = re.sub(r"\W+", "", (j["title"] + j["company"]).lower())
        if sig in names or not TITLE_OK.search(j["title"]) or TITLE_BAD.search(j["title"]): continue
        if re.search(r"\b(india|uk|united kingdom|europe|emea|canada only|philippines|latam|brazil|germany|apac)\b", j["location"], re.I) \
           and not re.search(r"\b(us|usa|united states|worldwide|anywhere|americas)\b", j["location"], re.I):
            continue
        names.add(sig); cands.append(j)
    cands = cands[:120]
    print(f"found {len(found)}, new {len(new)}, to judge {len(cands)}")
    verdicts = judge(cands) if cands else {}
    kept = []
    for c in cands:
        v = verdicts.get(c["key"])
        if v and int(v.get("fit", 0)) >= 5 and v.get("level") != "senior":
            c.update(fit=int(v["fit"]), level=v.get("level", ""), remote=bool(v.get("remote")), why=v.get("why", ""), first_seen=TODAY)
            c.pop("desc", None); kept.append(c)
    jobs += kept
    kept.sort(key=lambda j: -j["fit"])
    maybes = [j for j in kept if j["fit"] < 7]
    kept = [j for j in kept if j["fit"] >= 7]          # only strong fits get texted; maybes go in the note
    os.makedirs(DATA, exist_ok=True)
    if not DRY: json.dump(seen, open(SEEN, "w"), indent=0); json.dump(jobs, open(JOBS, "w"), indent=1, ensure_ascii=False)
    stats = {"found": len(found), "new": len(new), "kept": len(kept), "maybe": len(maybes)}
    write_note(jobs, stats)
    esc = lambda s: html.escape(s or "")
    if kept:
        lines = [f"<b>Job Radar: {len(kept)} new AI automation job{'s' if len(kept) != 1 else ''}</b>"]
        for j in kept[:12]:
            lines.append(f"\n<b>{esc(j['title'])}</b>, {esc(j['company'])} ({esc(j['location'][:40])})\n"
                         f"Fit {j['fit']}/10 · {esc(j['level'])} · {esc(j['why'])}\n{esc(j['url'])}")
        if len(kept) > 12: lines.append(f"\n+{len(kept) - 12} more in the AI Automation Jobs note.")
        tg("\n".join(lines))
    elif not first_run and datetime.now().weekday() == 0:
        tg(f"Job Radar: no new AI automation jobs this week so far ({stats['found']} postings checked today). Still watching.")
    if errors: print("sources that failed:", ", ".join(errors))

if __name__ == "__main__":
    main()
