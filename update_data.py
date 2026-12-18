"""Collects TT Elite Series data from tt-series.com for the TT-Check app.

Writes:
  ratings.txt  - official Elo ranking
  official.txt - match history built from every player's page
  players.txt  - career wins/losses per player
  schedule.txt - today's and tomorrow's matches
Run by .github/workflows/update-ratings.yml

The public site moved rankings to /ranking-test/, player pages to
/ranking-test/?ttes_player=ID, and tournament boards to
/tournaments/?ttes_tournament=ID.
"""
import html, re, subprocess, sys, time, urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

from fast_update import (
    finished_from_page, finished_from_tournament, list_tournaments, tournament_title,
)

BASE = "https://www.tt-series.com/"
UA = {"User-Agent": "Mozilla/5.0 (TT-Check data updater)"}


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            return urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")
        except Exception as e:
            if i == tries - 1:
                print("FAILED", url, e)
                return ""
            time.sleep(5)


def table_rows(page):
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, flags=re.S | re.I):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)) for c in
                 re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
        rows.append([re.sub(r"\s+", " ", c).strip() for c in cells])
    return rows


def parse_ranking(page):
    """Name, Elo, and site player id from /ranking-test/, in board order.

    The site reuses rank numbers when Elo is tied, so dedupe by player id and
    renumber 1..N in the order the board lists them.
    """
    out, seen = [], set()
    for name, body in re.findall(r'<tr[^>]*data-player="([^"]+)"[^>]*>(.*?)</tr>', page or "", flags=re.S | re.I):
        name = html.unescape(name).strip()
        elo = re.search(r'class="ttes-ranking__elo"[^>]*>\s*([+-]?\d+)', body)
        pid = re.search(r"ttes_player=(\d+)", body)
        if not name or not elo or not pid or pid.group(1) in seen:
            continue
        seen.add(pid.group(1))
        out.append((name, int(elo.group(1)), pid.group(1)))
    if len(out) < 100:
        for c in table_rows(page or ""):
            if len(c) >= 3 and c[0].isdigit() and c[2].lstrip("-").isdigit() and c[1]:
                key = c[1]
                if key in seen:
                    continue
                seen.add(key)
                out.append((c[1], int(c[2]), None))
    return [(i + 1, n, e, pid) for i, (n, e, pid) in enumerate(out)]


def parse_career_stats(page):
    wins = re.search(r"<strong>\s*([\d,]+)\s*</strong>\s*<span>\s*Wins\s*</span>", page or "", flags=re.I)
    losses = re.search(r"<strong>\s*([\d,]+)\s*</strong>\s*<span>\s*Losses\s*</span>", page or "", flags=re.I)
    if not (wins and losses):
        return None
    return int(wins.group(1).replace(",", "")), int(losses.group(1).replace(",", ""))


def parse_player_matches(page, name):
    """Recent matches from the player history table. Newest first on the page."""
    chunk = re.search(r'<table class="ttes-ranking__history">(.*?)</table>', page or "", flags=re.S | re.I)
    if not chunk:
        return []
    matches = []
    for c in table_rows(chunk.group(1)):
        if len(c) < 3 or not re.match(r"\d{4}-\d{2}-\d{2}", c[0]):
            continue
        date = c[0][:10]
        opp = re.sub(r"\s+", " ", (c[1] or "").replace(",", " ")).strip()
        score_cell = c[2]
        m = re.match(r"(\d)[:\-/](\d)", re.sub(r"\s", "", score_cell or ""))
        if not m or not opp:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        if a == b or 3 not in (a, b):
            continue
        winner, loser = (name, opp) if a > b else (opp, name)
        score = f"{max(a, b)}-{min(a, b)}"
        elo_raw = c[3] if len(c) > 3 else ""
        elo = elo_raw if re.fullmatch(r"[+-]?\d+", elo_raw or "") else ""
        matches.append((date, winner, loser, score, elo if winner == name else None))
    return matches


def main():
    # ---------- 1. ratings ----------
    page = get(BASE + "ranking-test/")
    if not page or "ttes-ranking__rank" not in page:
        # Older bookmark still linked from some pages; try it, then fail clearly.
        page = get(BASE + "ranking/")
    as_of = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    m = re.search(r"as of\s*(\d{4}-\d{2}-\d{2})", page or "")
    if m:
        as_of = m.group(1)
    ranking = parse_ranking(page)
    if len(ranking) < 100:
        sys.exit(f"Only found {len(ranking)} players in the ranking, so nothing was changed.")
    with open("ratings.txt", "w", encoding="utf-8") as f:
        f.write(f"# Official TT Elite Series ranking as of {as_of} (updated automatically)\n")
        f.write("# rank | name | elo | site player id\n")
        for r, n, e, pid in ranking:
            if pid:
                f.write(f"{r}\t{n}\t{e}\t{pid}\n")
            else:
                f.write(f"{r}\t{n}\t{e}\n")
    print(f"Ratings: {len(ranking)} players as of {as_of}")

    # ---------- 2. each player's recent matches ----------
    # From each page we get that player's matches in order, so we can number
    # them within a day (1 = first match that day).
    seen = defaultdict(lambda: defaultdict(list))   # key -> page player -> [(idx, elo)]
    career = {}
    players = [(n, pid) for _, n, _, pid in ranking if pid]
    names = list(dict.fromkeys(n for _, n, _, _ in ranking))

    def fetch_player(item):
        name, pid = item
        page = get(BASE + "ranking-test/?ttes_player=" + pid)
        time.sleep(0.3)
        return name, page

    # read 4 pages at a time to keep each run short
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = list(pool.map(fetch_player, players))
    print(f"  {sum(1 for _, p in pages if p)} of {len(players)} player pages read")

    for name, page in pages:
        stats = parse_career_stats(page)
        if stats:
            career[name] = stats
        matches = parse_player_matches(page, name)
        matches.reverse()                     # oldest first
        oldest = matches[0][0] if matches else None
        count = defaultdict(int)
        for date, winner, loser, score, elo in matches:
            count[date] += 1
            # the oldest date on the page may be cut off, so its numbers aren't reliable
            idx = count[date] if (date != oldest or len(matches) < 30) else None
            seen[(date, winner, loser, score)][name].append((idx, elo if name == winner else None))

    # Pair up the same match seen on both players' pages (k-th with k-th).
    fresh = defaultdict(list)                 # key -> [(iw, il, elo)]
    for key, by_page in seen.items():
        date, winner, loser, score = key
        wl, ll = by_page.get(winner, []), by_page.get(loser, [])
        for k in range(max(len(wl), len(ll))):
            iw, elo = wl[k] if k < len(wl) else (None, None)
            il = ll[k][0] if k < len(ll) else None
            fresh[key].append((iw, il, elo))

    # ---------- 3. merge with history already saved ----------
    old = defaultdict(list)
    try:
        for line in open("official.txt", encoding="utf-8"):
            p = [x.strip() for x in line.split("|")]
            if line.startswith("#") or len(p) < 4:
                continue
            num = lambda s: int(s) if s.isdigit() else None
            old[tuple(p[:4])].append((num(p[4]) if len(p) > 4 else None,
                                      num(p[5]) if len(p) > 5 else None,
                                      (p[6] if len(p) > 6 else "") or None))
    except FileNotFoundError:
        pass

    merged = dict(old)
    for key, recs in fresh.items():
        prev = old.get(key, [])
        if len(recs) >= len(prev):
            out = []
            for k, (iw, il, elo) in enumerate(recs):
                piw, pil, pelo = prev[k] if k < len(prev) else (None, None, None)
                out.append((iw or piw, il or pil, elo or pelo))
            merged[key] = out

    def order(item):
        (date, winner, loser, score), rec = item
        return (date, rec[0] or rec[1] or 99)

    lines = sorted(((k, r) for k, recs in merged.items() for r in recs), key=order)
    with open("official.txt", "w", encoding="utf-8") as f:
        f.write("# Official results collected from tt-series.com (updated automatically)\n")
        f.write(f"# updated {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')}\n")
        f.write("# date | winner | loser | score | winner's match # that day | loser's match # that day | winner's Elo change\n")
        for (date, winner, loser, score), (iw, il, elo) in lines:
            f.write(f"{date} | {winner} | {loser} | {score} | {iw or ''} | {il or ''} | {elo or ''}\n")
    print(f"Matches: {len(lines)} saved ({len(lines) - sum(len(v) for v in old.values())} new)")

    with open("players.txt", "w", encoding="utf-8") as f:
        f.write("# Career record from tt-series.com: name | wins | losses\n")
        for name, (w, l) in sorted(career.items()):
            f.write(f"{name} | {w} | {l}\n")

    # ---------- 4. today's and tomorrow's schedule ----------
    if ZoneInfo is not None:
        try:
            now_pl = datetime.now(ZoneInfo("Europe/Warsaw"))
        except Exception:
            now_pl = datetime.now(timezone.utc) + timedelta(hours=2)
    else:
        now_pl = datetime.now(timezone.utc) + timedelta(hours=2)
    wanted = {(now_pl + timedelta(days=k)).date() for k in (-1, 0, 1, 2)}
    canon = {re.sub(r"\s+", " ", n).lower(): n for n in names}

    posts, _ = list_tournaments(wanted)
    sched = []
    for url, day, slug in posts:
        page = get(url)
        tname = tournament_title(page, slug)
        rows_found = finished_from_tournament(page, day, canon)
        if not rows_found:
            night = "night" in slug.lower() or "night" in tname.lower()
            rows_found = finished_from_page(page, day, canon, night)
        for date, hm, p1, p2, sets in rows_found:
            res = f"{sets[0]}:{sets[1]}" if sets else ""
            sched.append((date.isoformat(), hm, tname, p1, p2, res))
        time.sleep(0.3)

    sched.sort()
    with open("schedule.txt", "w", encoding="utf-8") as f:
        f.write("# Match schedule from tt-series.com, Polish time (updated automatically)\n")
        f.write("# date | time | tournament | player 1 | player 2 | result\n")
        for row in sched:
            f.write(" | ".join(row) + "\n")
    print(f"Schedule: {len(sched)} matches from {len(posts)} tournaments")
    subprocess.run(["git", "add", "schedule.txt"], check=False)   # so the workflow saves it too

    # Daily snapshot of the official ratings, so their accuracy can be measured later
    snap = f"{as_of}\t" + "\t".join(f"{n}={e}" for _, n, e, _ in ranking) + "\n"
    try:
        kept = [l for l in open("ratings_history.txt", encoding="utf-8") if not l.startswith(as_of + "\t")]
    except FileNotFoundError:
        kept = ["# One line per day: date, then name=Elo for every player\n"]
    open("ratings_history.txt", "w", encoding="utf-8").writelines(kept + [snap])
    subprocess.run(["git", "add", "ratings_history.txt"], check=False)
    print(f"Ratings history: {len(kept)} earlier days on file")

    # Full head-to-head for pairs on the schedule. A few dozen per run, so this
    # pass stays short. The match page and the win chance both read h2h.txt.
    try:
        from h2h_fetch import refresh_h2h
        refresh_h2h()
    except Exception as e:
        print("Head-to-head refresh failed:", e)


if __name__ == "__main__":
    main()
