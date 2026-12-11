"""Job board sweep: runs on the Mac Mini at 7:00 and 15:05 (com.wendell.job-radar).

Pulls every source, reads each candidate's full posting, has Claude score it against profile.md,
and keeps only real fits (fit 6+, asks 3 years or less, not CRM/engineering/one-tool admin).
New jobs go into data/board.json, get texted on Telegram, rewrite the Obsidian note, and are
and data/jobs.json is published to the job board artifact from a MacBook session (sync_board.py).
Run: python3 sweep.py [--notify]   |   python3 sweep.py --audit  (re-check everything on the board)
"""
import json, os, re, subprocess, sys, urllib.parse, urllib.error
from datetime import datetime
import radar

BOARD = os.path.join(radar.DATA, "board.json")
REJECTED = os.path.join(radar.DATA, "rejected.json")   # keys already judged and turned down (never re-judged)
PENDING = os.path.join(radar.DATA, "pending")
FIELDS = ("title","company","location","source","posting","apply","search","posted","pay","fit","level","remote","type","years","req","what","why","added",
          "hybrid","pay_min","pay_max","degree","fits_you","where")

# Where he'll go (2026-12-04): remote anywhere (any pay, internships fine); in person or hybrid near Eugene/Portland/Vancouver WA
# (any pay); anywhere else in person only if the pay can reach $100K+. No jobs that require a bachelor's degree.
LOCAL = re.compile(r"eugene|springfield,? or|portland(?!,? (me|maine))|beaverton|hillsboro|gresham|lake oswego|tigard|tualatin|"
                   r"wilsonville|happy valley|milwaukie|oregon city|vancouver,? (wa|washington)|camas|corvallis|albany,? or", re.I)
def annual(x):
    """'$75,000 - $95,000 a year' / '$20 an hour' / '160K-200K Annually' / '$4,500 a month' -> (min, max) per year, or (None, None)."""
    t = str(x or "").replace(",", "")
    nums = [float(n) * (1000 if k.lower() == "k" else 1) for n, k in re.findall(r"\$?(\d+(?:\.\d+)?)\s*([kK]?)", t)]
    nums = [n for n in nums if n >= 7]
    if not nums: return None, None
    mult = 2080 if re.search(r"hour|/hr|hourly", t, re.I) else 12 if re.search(r"month", t, re.I) else 52 if re.search(r"week", t, re.I) else 1
    lo, hi = min(nums) * mult, max(nums) * mult
    if hi < 1000: return None, None
    return int(lo), int(hi)
def where(loc, remote, hybrid):
    if remote: return "remote"
    return "local" if LOCAL.search(loc or "") else "away"

def doc_id(b):
    import hashlib
    return re.sub(r"[^A-Za-z0-9_\-]", "-", b["source"])[:20] + "-" + hashlib.sha1(b["key"].encode()).hexdigest()[:12]

_extra = {}                               # key -> {"apply": ..., "site": ...} from sources that expose them
def remoteok():
    d = json.loads(radar.get("https://remoteok.com/api"))
    out = []
    for j in d:
        if not (isinstance(j, dict) and j.get("id")): continue
        x = radar.job("RemoteOK", j["id"], j.get("position", ""), j.get("company", ""), j.get("location", ""), j.get("url", ""),
                      j.get("date", ""), "", j.get("description", ""))
        if j.get("apply_url"): _extra[x["key"]] = {"apply": j["apply_url"]}
        out.append(x)
    return out

def workable():
    out = radar.workable()
    # Workable is the employer's own applicant system, so its posting page is the direct apply page.
    for x in out: _extra[x["key"]] = {"apply": x["url"]}
    return out

SH_QUERIES = ["AI automation", "AI operations", "AI analyst", "AI associate", "AI specialist", "AI intern", "AI coordinator",
              "automation specialist", "workflow automation", "AI generalist", "junior AI", "entry level AI", "AI enablement",
              "AI implementation", "business systems analyst", "no-code automation", "prompt engineer", "operations analyst AI",
              "founder's associate", "chief of staff", "executive assistant AI", "operations associate", "business operations associate", "AI assistant",
              "AI automation agency", "AI consultant", "automation consultant", "AI implementation associate", "growth operations", "AI agency"]
def _next_data(t):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', t, re.S)
    return json.loads(m.group(1))["props"]["pageProps"] if m else {}
def simplyhired():
    """SimplyHired (Indeed's listings): US-wide, remote, Eugene and Portland. 6 searches per run, rotating, slow,
    and it stops for the run after 3 refusals in a row (it blocks fast bursts of requests)."""
    import time
    out, fails = [], 0
    i = (datetime.now().timetuple().tm_yday * 2 + (datetime.now().hour >= 12)) % 5
    for q in SH_QUERIES[i * 6:i * 6 + 6]:
        for loc in ("", "Remote", "Eugene, OR", "Portland, OR"):
            cur = ""
            for page in range(3 if loc in ("", "Remote") else 1):
                url = "https://www.simplyhired.com/search?" + urllib.parse.urlencode({"q": q, "l": loc, **({"cursor": cur} if cur else {})})
                try: pp = _next_data(radar.get(url)); fails = 0
                except Exception as e:
                    print("simplyhired skip", q, loc, e); fails += 1
                    if fails >= 3: print("simplyhired: blocked, stopping for this run"); return out
                    time.sleep(30); break
                for j in pp.get("jobs", []):
                    tags = j.get("requirements") or []
                    if any(re.search(r"senior|mid[- ]level", t, re.I) for t in tags): continue
                    x = radar.job("SimplyHired", j["jobKey"], j.get("title", ""), j.get("company", ""), j.get("location", ""),
                                  "https://www.simplyhired.com/job/" + j["jobKey"],
                                  datetime.fromtimestamp(j["dateOnIndeed"] / 1000).strftime("%Y-%m-%d") if j.get("dateOnIndeed") else "",
                                  j.get("salaryInfo", ""), (j.get("snippet") or "") + " " + ", ".join(tags + (j.get("uncategorized") or [])))
                    out.append(x)
                cur = (pp.get("pageCursors") or {}).get(str(page + 2), "")
                time.sleep(5)
                if not cur: break
    return out

BI_QUERIES = ["AI automation", "AI operations", "AI analyst", "automation", "AI associate", "AI specialist", "AI intern", "business systems",
              "founder's associate", "chief of staff", "executive assistant", "operations associate", "business operations",
              "AI consultant", "automation consultant", "AI agency", "growth operations"]
def builtin():
    """Built In entry-level search, US and remote."""
    import time
    out = []
    for q in BI_QUERIES:
        for page in (1, 2):
          for base in ("https://builtin.com/jobs/entry-level?", "https://builtin.com/jobs/remote/entry-level?"):
            try: t = radar.get(base + urllib.parse.urlencode({"search": q, "page": page}))
            except Exception as e: print("builtin skip", q, e); break
            cards = t.split('data-id="job-card"')[1:]
            for c in cards:
                link = re.search(r'href="(/job/[^"]+/(\d+))"', c)
                if not link: continue
                bits = [b for b in (radar.clean(x) for x in re.split(r"<[^>]+>", c)) if b]
                title = re.search(r'data-id="job-card-title"[^>]*>([^<]+)<', c)
                comp = re.search(r'data-id="company-title"[^>]*>(?:\s*<[^>]+>)*\s*([^<]+)<', c)
                loc = next((b for b in bits if re.fullmatch(r"Remote|In-Office|Hybrid|.+, USA|\d+ Locations", b) and b not in ("In-Office", "Hybrid")), "")
                loc = ("Remote" if "Remote" in bits else "") + (", " if "Remote" in bits and loc and loc != "Remote" else "") + (loc if loc != "Remote" else "")
                pay = next((b for b in bits if re.search(r"\d+K.*(Annually|Hourly)", b)), "")
                out.append(radar.job("Built In", link.group(2), title.group(1) if title else bits[1] if len(bits) > 1 else "",
                                     comp.group(1) if comp else bits[0] if bits else "", loc, "https://builtin.com" + link.group(1),
                                     "", pay, " ".join(bits[-3:])))
            time.sleep(2)
            if len(cards) < 20: break
    return out

SOURCES = [radar.linkedin, simplyhired, builtin, workable, radar.remotive, remoteok, radar.himalayas, radar.jobicy, radar.workingnomads, radar.yc, radar.yc_companies, radar.hn]
DIRECT = {"YC", "Hacker News"}

def full_desc(j):
    """Best effort: the whole posting text, so requirements (years, degree) can be checked."""
    src, url = j["source"], j.get("posting") or j.get("url", "")
    try:
        if src == "Workable":
            t = radar.get(url)
            parts = [json.loads('"' + m.group(1) + '"') for m in re.finditer(r'"(?:description|requirementsSection)":"((?:[^"\\]|\\.)*)"', t)]
            return radar.clean(" ".join(parts))
        if src == "Himalayas":
            d = json.loads(radar.get("https://himalayas.app/jobs/api/search?q=" + urllib.parse.quote(j["title"])))
            for x in d.get("jobs", []):
                if url.split("?")[0] in (x.get("applicationLink") or "") + " " + (x.get("guid") or ""):
                    return radar.clean(x.get("description", ""))
        if src == "Hacker News":
            return radar.clean(json.loads(radar.get("https://hn.algolia.com/api/v1/items/" + url.split("id=")[-1])).get("text", ""))
        if src == "LinkedIn":
            t = radar.get("https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/" + url.rstrip("/").split("/")[-1])
            m = re.search(r'show-more-less-html__markup[^>]*>([\s\S]*?)</div>', t)
            crit = " ".join(radar.clean(x) for x in re.findall(r'description__job-criteria-text[^>]*>([^<]*)<', t))
            return radar.clean(m.group(1) if m else "") + " Criteria: " + crit
        if src == "SimplyHired":
            pp = _next_data(radar.get(url))
            if pp.get("encodedApplyUrl"):
                a = urllib.parse.unquote(pp["encodedApplyUrl"])
                _extra.setdefault(j["key"], {})["apply"] = a if a.startswith("http") else "https://www.simplyhired.com" + a
            return radar.clean(pp.get("jobDescriptionHtml", "")) + " Experience: " + json.dumps(pp.get("experience") or "") + " " + json.dumps(pp.get("qualifications") or "")
        if src in ("YC", "RemoteOK", "Remotive", "Jobicy", "Working Nomads", "Built In"):
            t = radar.get(url)
            return radar.clean(re.sub(r"<(script|style)[\s\S]*?</\1>", " ", t))[:8000]
    except Exception as e:
        print("  no full text:", j["title"][:40], e)
    return ""

CLOSED = re.compile(r"no longer accepting applications|not accepting applications|applications (are|have) closed|this (job|position|role|posting) "
                    r"(has )?(expired|is closed|is no longer|has been filled|has been closed|was removed)|job (posting )?(is )?no longer available|"
                    r"position has been filled|posting (has been )?(closed|removed)|job (you are|you're) looking for (is|was) no longer", re.I)
MAX_AGE = 60
REJUDGE_DAYS = {"2026-12-07", "2026-12-10"}   # 1-2 yrs experience now fine, fit 5+ kept      # days: older postings are usually filled even when the page is still up
def still_open(j):
    """False when the posting is gone, expired or closed; True when open or we can't tell."""
    if j.get("posted"):
        try:
            if (datetime.now() - datetime.strptime(j["posted"][:10], "%Y-%m-%d")).days > MAX_AGE: return False
        except ValueError: pass
    url = j.get("posting") or j.get("url", "")
    if not url: return True
    try:
        if j["source"] == "LinkedIn":
            t = radar.get("https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/" + url.rstrip("/").split("/")[-1])
        else: t = radar.get(url)
    except urllib.error.HTTPError as e: return e.code not in (404, 410)
    except Exception: return True
    if j["source"] == "SimplyHired":
        pp = _next_data(t)
        if pp.get("expired") or pp.get("jobFound") is False: return False
    return not CLOSED.search(radar.clean(re.sub(r"<(script|style)[\s\S]*?</\1>", " ", t))[:30000])

def focus(text, base=""):
    """Requirement sentences first (years, degree, experience), then the start of the posting."""
    text = text or base or ""
    req = [x for x in re.split(r"(?<=[.;!?])\s+|\s(?=[-•·])", text) if re.search(r"year|yrs|experience|degree|bachelor|required|must have|qualif", x, re.I)]
    return (" ".join(req)[:1800] + " || " + text[:1200]).strip()            # YC and HN posts are the company's own posting

def judge(cands):
    profile = open(os.path.join(radar.BASE, "profile.md")).read()
    res = {}
    for i in range(0, len(cands), 20):
        batch = [{"key": c["key"], "title": c["title"], "company": c["company"], "location": c["location"], "pay": c["pay"],
                  "text": c.get("full", "") or c.get("desc", "")[:700]} for c in cands[i:i + 20]]
        prompt = (profile + "\n\nRate each job posting below for fit with this target job (10 = the ARI job at another company). Founder-side and ops-with-AI jobs in the Widened section are also wanted: score them by that section, not against ARI. Score every job on whether HE could realistically do it and get hired. "
                  "Read the requirements in the text carefully. HARD RULES: if it asks for 3+ years of experience, is clearly mid-level or above, "
                  "or manages a team, fit is at most 3. Asking for 1-2 years of experience is FINE for him (his own projects count): "
                  "do not lower the fit for it, and call such a job level entry. A bachelor's degree that accepts equivalent experience is fine. If the text "
                  "has no requirements to check, say so in req and cap fit at 6. Also write a one-sentence plain rundown of "
                  "what the job actually is.\n"
                  'Reply with ONLY a JSON array: [{"key": "...", "fit": 1-10, "level": "intern|entry|mid|senior", '
                  '"remote": true/false, "us": true/false, "type": "full-time|part-time|internship|contract|unknown", '
                  '"years": minimum years of experience asked for as a number or null if not stated, '
                  '"req": "the key requirements in a few words, e.g. 2+ yrs ops, bachelor degree, Zapier", '
                  '"what": "what the job is, one sentence", "why": "one short sentence on the fit for HIM specifically", '
                  '"hybrid": true if it is hybrid (part in office), "remote": true ONLY if fully remote, '
                  '"degree": "required" if a bachelor\'s degree is required with no alternative, "equivalent_ok" if it accepts equivalent experience, '
                  '"student_ok" if it is for current students/degree in progress, "none" if no degree is mentioned, '
                  '"pay_min": lowest yearly pay in USD stated anywhere (hourly x 2080, monthly x 12) or null, "pay_max": highest yearly pay stated or null, '
                  '"fits_you": "one plain sentence to him (second person, no jargon): why he can realistically get this, e.g. no degree needed, remote, no experience asked"}]\n\nJOBS:\n'
                  + json.dumps(batch, ensure_ascii=False))
        claude = os.path.expanduser("~/.local/bin/claude")
        cmd = [claude if os.path.exists(claude) else "claude", "-p", "--model", "sonnet", "--no-session-persistence",
               "--output-format", "json", "--disallowedTools", "Bash,Edit,Write,Read,WebFetch,WebSearch,Glob,Grep,Task"]
        work = os.path.join(radar.DATA, ".judge-cwd"); os.makedirs(work, exist_ok=True)
        try:
            r = subprocess.run(cmd, input=prompt, cwd=work, capture_output=True, text=True, timeout=600)
            arr = json.loads(re.search(r"\[[\s\S]*\]", json.loads(r.stdout).get("result", "")).group(0))
            for a in arr: res[a["key"]] = a
        except Exception as e:
            print("judge batch failed:", e)
        print(f"judged {min(i + 20, len(cands))}/{len(cands)}", flush=True)
    return res

def keep(a):
    yrs = a.get("years")
    try: yrs = float(yrs) if yrs is not None else None
    except (TypeError, ValueError): yrs = None
    lvl_ok = a.get("level") in ("intern", "entry") or (a.get("level") == "mid" and yrs is not None and yrs <= 2)
    if not (int(a.get("fit", 0)) >= 5 and lvl_ok and a.get("us") is not False
            and (yrs is None or yrs <= 2)): return False
    if a.get("degree") == "required": return False
    w = where(a.get("_loc", ""), a.get("remote") is True, a.get("hybrid"))
    if w != "away": return True
    if big_pay(a, a.get("_pay")): return True
    return int(a.get("fit", 0)) >= STRONG          # strong fit: worth a look even in person elsewhere under $100K (2026-12-08)

STRONG = 7
def big_pay(a, pay):
    hi = a.get("pay_max") or annual(pay)[1]
    try: return float(hi or 0) >= 100000
    except (TypeError, ValueError): return False

def entry(c, a, added):
    ex = _extra.get(c["key"], {})
    return {"key": c["key"], "title": c["title"], "company": c["company"], "location": c["location"] or "Not listed",
            "source": c["source"], "posting": c.get("posting") or c["url"],
            "apply": c.get("apply") or ex.get("apply") or (c["url"] if c["source"] in DIRECT else ""),
            "search": "https://www.google.com/search?q=" + urllib.parse.quote(f'{c["company"]} "{c["title"]}" careers apply'),
            "posted": c.get("posted", ""), "pay": c.get("pay", ""), "fit": int(a["fit"]), "level": a.get("level", ""),
            "remote": bool(a.get("remote")), "type": a.get("type", "unknown"), "years": a.get("years"),
            "req": a.get("req", ""), "what": a.get("what", ""), "added": added,
            "why": ("Relocation, under $100K (strong fit). " if where(c.get("location", ""), a.get("remote") is True, a.get("hybrid")) == "away"
                    and not big_pay(a, c.get("pay")) else "") + a.get("why", ""),
            "hybrid": bool(a.get("hybrid")) and not a.get("remote"), "degree": a.get("degree", "none"), "fits_you": a.get("fits_you", ""),
            "pay_min": a.get("pay_min") or annual(c.get("pay"))[0], "pay_max": a.get("pay_max") or annual(c.get("pay"))[1],
            "where": where(c.get("location", ""), a.get("remote") is True, a.get("hybrid"))}

def audit():
    """Re-check every job already on the board against its full posting; drop the ones he can't get."""
    board = json.load(open(BOARD))
    for b in board:
        b["full"] = focus(full_desc(b), b.get("what", "")); print(("ok  " if b["full"] else "--  ") + b["title"][:60], flush=True)
    v = judge(board)
    kept, dropped = [], []
    for b in board:
        a = v.get(b["key"])
        if a: a["_loc"], a["_pay"] = b.get("location", ""), b.get("pay", "")
        if a and keep(a): kept.append(entry(b, a, b["added"]))
        else: dropped.append((b["title"], b["company"], a and a.get("years"), a and a.get("fit"), a and a.get("req")))
    json.dump(sorted(kept, key=lambda b: -b["fit"]), open(BOARD, "w"), indent=1, ensure_ascii=False)
    json.dump(dropped, open(os.path.join(radar.DATA, "dropped.json"), "w"), indent=1, ensure_ascii=False)
    print(f"kept {len(kept)}, dropped {len(dropped)}")
    for d in dropped: print("  DROP", d)

def note(board, stats):
    path = os.environ.get("RADAR_NOTE")
    if not path: return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    L = ["# AI Automation Jobs", "", f"*Updated {datetime.now().strftime('%Y-%m-%d %H:%M')} by the Mac Mini (7:00 and 15:00). "
         "Don't edit by hand. Track status on the job board: https://claude.ai/artifact/RXKtpjgV7u4H2jwusEY1uH*", "",
         f"Last run: checked {stats['found']} postings, judged {stats['judged']}, added {stats['added']}.", "",
         "| Added | Fit | Job | Company | Where | Asks for |", "|---|---|---|---|---|---|"]
    for b in sorted(board, key=lambda b: (b["added"], b["fit"]), reverse=True):
        c = lambda x: str(x or "").replace("|", "/")
        L.append(f"| {b['added']} | {b['fit']} | [{c(b['title'])}]({b['apply'] or b['posting']}) | {c(b['company'])} | {c(b['location'])[:40]} | {c(b['req'])[:90]} |")
    open(path, "w").write("\n".join(L) + "\n")

def main():
    board = json.load(open(BOARD)) if os.path.exists(BOARD) else []
    rejected = set(json.load(open(REJECTED))) if os.path.exists(REJECTED) else set()
    old = os.path.join(radar.DATA, "dropped.json")
    dropped = json.load(open(old)) if os.path.exists(old) else []
    closed = [b for b in board if not still_open(b)]            # expired / filled / too old: take them off the board
    for b in closed:
        print("CLOSED, removed:", b["title"][:50], "|", b["company"]); dropped.append((b["title"], b["company"], None, None, "closed or expired"))
    board = [b for b in board if b not in closed]
    json.dump(dropped, open(old, "w"), indent=1, ensure_ascii=False)
    skip = {b["key"] for b in board} | {b["key"] for b in closed} | rejected | {d[0] + d[1] for d in dropped}
    if datetime.now().strftime("%Y-%m-%d") in REJUDGE_DAYS:   # one-off: re-judge past rejects after a rule change
        skip = {b["key"] for b in board} | {b["key"] for b in closed} | {d[0] + d[1] for d in dropped if d[4] == "closed or expired"}
        print("re-judging past rejects under the new rules")
    sig = lambda j: re.sub(r"\W+", "", (j["title"] + j["company"]).lower())
    sigs = {sig(b) for b in board}
    found = []
    for src in SOURCES:
        try:
            got = src(); found += got; print(f"{src.__name__}: {len(got)}", flush=True)
        except Exception as e:
            print(f"{src.__name__} FAILED: {e}")
    cands = []
    for j in found:
        if j["key"] in skip or (j["title"] + j["company"]) in skip or sig(j) in sigs: continue
        if not (radar.title_ok(j) or (j["source"] == "YC" and radar.TITLE_WIDE.search(j["title"]) and not radar.TITLE_BAD.search(j["title"]))):
            rejected.add(j["key"]); continue
        lo_hi = annual(j.get("pay"))[1]
        if lo_hi and lo_hi < 100000 and not re.search(r"remote|anywhere", j.get("location", ""), re.I) and not LOCAL.search(j.get("location", "")) \
                and j.get("location") and not re.search(r"remote", j["title"], re.I):
            j["_low"] = True                       # judged last: only a strong fit gets through
        sigs.add(sig(j)); cands.append(j)
    cands = sorted(cands, key=lambda j: j.get("_low", False))[:200]
    print(f"found {len(found)}, to judge {len(cands)}", flush=True)
    for c in cands:
        c["posting"] = c["url"]; c["full"] = focus(full_desc(c), c.get("desc", ""))
    v = judge(cands) if cands else {}
    today = datetime.now().strftime("%Y-%m-%d")
    new = []
    for c in cands:
        if c["key"] not in v: continue                 # judge failed: try again next run
        v[c["key"]]["_loc"], v[c["key"]]["_pay"] = c.get("location", ""), c.get("pay", "")
        if keep(v[c["key"]]) and still_open(c): new.append(entry(c, v[c["key"]], today))
        else: rejected.add(c["key"])
    board += new
    board.sort(key=lambda b: (-b["fit"], b["added"]))
    json.dump(board, open(BOARD, "w"), indent=1, ensure_ascii=False)
    json.dump(sorted(rejected), open(REJECTED, "w"), indent=0)
    print(f"added {len(new)}, removed {len(closed)} closed; board now {len(board)}")
    note(board, {"found": len(found), "judged": len(v), "added": len(new)})
    if "--notify" in sys.argv and new:
        e = lambda x: __import__("html").escape(str(x or ""))
        lines = [f"<b>Job board: {len(new)} new job{'s' if len(new) != 1 else ''} like ARI</b>"]
        for b in new[:10]:
            lines.append(f"\n<b>{e(b['title'])}</b>, {e(b['company'])} ({e(b['location'][:40])})\nFit {b['fit']}/10 · Asks for: {e(b['req'])}\n{e(b['apply'] or b['posting'])}")
        lines.append("\nBoard: https://claude.ai/artifact/RXKtpjgV7u4H2jwusEY1uH")
        radar.tg("\n".join(lines))

if __name__ == "__main__":
    audit() if "--audit" in sys.argv else main()
