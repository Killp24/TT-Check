"""Save full head-to-head lists from the official tt-series page.

Player profiles only keep the last ~100 matches, so older meetings never land in
official.txt. The ranking head-to-head view still has them. The win chance reads
the full career series in this file. It does not use a recent slice of it.

Pairs are fetched from /ranking-test/?ttes_player=ID&ttes_h2h=OPP_ID.
"""
import html
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

BASE = "https://www.tt-series.com/"
RANK = BASE + "ranking-test/"
UA = {"User-Agent": "Mozilla/5.0 (TT-Check data updater)"}


def _get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.build_opener().open(req, timeout=45) as res:
                return res.read().decode("utf-8", "replace")
        except Exception as e:
            if i == tries - 1:
                print("FAILED h2h", url, e, flush=True)
                return ""
            time.sleep(2 + i)


def _cells(tr):
    cells = [html.unescape(re.sub(r"<[^>]+>", "", c)) for c in
             re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
    return [re.sub(r"\s+", " ", c).strip() for c in cells]


def load_player_ids(ratings_path="ratings.txt", page=None):
    """Map canonical name -> site player id."""
    ids = {}
    try:
        for line in open(ratings_path, encoding="utf-8"):
            if line.startswith("#"):
                continue
            p = line.rstrip("\n").split("\t")
            if len(p) >= 4 and p[3].isdigit():
                ids[p[1]] = p[3]
    except FileNotFoundError:
        pass
    if ids:
        return ids
    # Fresh ranking page when ratings.txt has no ids yet.
    page = page if page is not None else _get(RANK)
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page or "", flags=re.S | re.I):
        link = re.search(r'href="[^"]*\?ttes_player=(\d+)"[^>]*>([^<]+)<', tr)
        if link:
            ids[html.unescape(link.group(2)).strip()] = link.group(1)
    return ids


def parse_h2h_page(page, p1, p2):
    """Rows of (date, winner, loser, score) from a filtered player history table.

    Scores are from p1's point of view on that page.
    """
    if not page:
        return None
    # Confirm the filter is for this opponent when the summary line is present.
    summary = re.search(
        r"H2H vs\s+" + re.escape(p2) + r"\s*:\s*(\d+)\s+wins\s*·\s*(\d+)\s+losses",
        page, flags=re.I)
    chunk = re.search(r'<table class="ttes-ranking__history">(.*?)</table>', page, flags=re.S | re.I)
    if not chunk:
        return [] if summary else None
    rows = []
    for c in (_cells(tr) for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", chunk.group(1), flags=re.S | re.I)):
        if len(c) < 3 or not re.match(r"\d{4}-\d{2}-\d{2}", c[0]):
            continue
        if re.sub(r"\s+", " ", c[1]).strip() != p2:
            continue
        m = re.match(r"(\d)[:\-/](\d)", re.sub(r"\s", "", c[2] or ""))
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        if a == b or 3 not in (a, b):
            continue
        winner, loser = (p1, p2) if a > b else (p2, p1)
        rows.append((c[0][:10], winner, loser, f"{max(a, b)}-{min(a, b)}"))
    if summary is None and not rows:
        return None
    return rows


def fetch_pair(p1, p2, ids):
    a, b = ids.get(p1), ids.get(p2)
    if not a or not b:
        return None
    page = _get(f"{RANK}?ttes_player={a}&ttes_h2h={b}")
    time.sleep(0.15)
    return parse_h2h_page(page, p1, p2)


def pair_key(a, b):
    return tuple(sorted((a, b)))


def load_h2h(path):
    """Return (fetched iso by pair, list of match tuples)."""
    fetched = {}
    rows = []
    try:
        lines = open(path, encoding="utf-8")
    except FileNotFoundError:
        return fetched, rows
    for line in lines:
        if line.startswith("# pair |"):
            p = [x.strip() for x in line.split("|")]
            if len(p) >= 4:
                fetched[pair_key(p[1], p[2])] = p[3]
            continue
        if line.startswith("#") or "|" not in line:
            continue
        p = [x.strip() for x in line.split("|")]
        if len(p) >= 4 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p[0]):
            rows.append((p[0], p[1], p[2], p[3]))
    return fetched, rows


def schedule_pairs(path):
    pairs = []
    seen = set()
    try:
        lines = open(path, encoding="utf-8")
    except FileNotFoundError:
        return pairs
    for line in lines:
        if line.startswith("#") or "|" not in line:
            continue
        p = [x.strip() for x in line.split("|")]
        if len(p) < 5 or not p[3] or not p[4] or p[3] == p[4]:
            continue
        key = pair_key(p[3], p[4])
        if key in seen:
            continue
        seen.add(key)
        pairs.append(key)
    return pairs


def write_h2h(path, fetched, rows):
    by_pair = {}
    for date, winner, loser, score in rows:
        by_pair.setdefault(pair_key(winner, loser), []).append((date, winner, loser, score))
    keys = sorted(set(fetched) | set(by_pair))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    out = [
        "# Head-to-head from tt-series.com/ranking-test/ (ttes_h2h). The win chance uses the full career series in this file.\n",
        f"# updated {now}\n",
    ]
    for key in keys:
        stamp = fetched.get(key, "")
        out.append(f"# pair | {key[0]} | {key[1]} | {stamp}\n")
        for date, winner, loser, score in sorted(by_pair.get(key, [])):
            out.append(f"{date} | {winner} | {loser} | {score}\n")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(out)
    os.replace(tmp, path)


def refresh_h2h(schedule_path="schedule.txt", h2h_path="h2h.txt", limit=60, max_age_hours=18, workers=4):
    """Refresh up to `limit` scheduled pairs older than `max_age_hours`. Returns how many were fetched."""
    ids = load_player_ids()
    if not ids:
        print("Head-to-head: no player ids, left the saved file alone.")
        return 0
    fetched, rows = load_h2h(h2h_path)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max_age_hours)

    def stale(key):
        stamp = fetched.get(key)
        if not stamp:
            return True
        try:
            seen = datetime.strptime(stamp, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        except ValueError:
            return True
        return seen < cutoff

    wanted = [key for key in schedule_pairs(schedule_path) if stale(key)]
    wanted.sort(key=lambda key: fetched.get(key) or "")
    todo = wanted[:limit]
    if not todo:
        print("Head-to-head: scheduled pairs are already saved.")
        return 0

    def one(key):
        a, b = key
        # Fetch with the first name as the page player so scores are from that side.
        got = fetch_pair(a, b, ids)
        return key, got

    done = 0
    fresh_rows = {}
    replaced = set()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(one, key) for key in todo]
        for fut in as_completed(futs):
            key, got = fut.result()
            if got is None:
                continue
            replaced.add(key)
            fetched[key] = now.strftime("%Y-%m-%dT%H:%MZ")
            fresh_rows[key] = got
            done += 1
            if done % 25 == 0 or done == len(todo):
                write_h2h(h2h_path, fetched, [row for row in rows if pair_key(row[1], row[2]) not in replaced] +
                          [row for got in fresh_rows.values() for row in got])
                print(f"  head-to-head {done} of {len(todo)}", flush=True)
    if not replaced:
        print("Head-to-head: nothing new came back.")
        return 0
    kept = [row for row in rows if pair_key(row[1], row[2]) not in replaced]
    for key, got in fresh_rows.items():
        kept.extend(got)
    write_h2h(h2h_path, fetched, kept)
    print(f"Head-to-head: refreshed {done} pairs, {sum(len(v) for v in fresh_rows.values())} meetings.")
    return done


def main():
    limit, age = 60, 18
    args = sys.argv[1:]
    if "--limit" in args:
        limit = int(args[args.index("--limit") + 1])
    if "--max-age" in args:
        age = float(args[args.index("--max-age") + 1])
    refresh_h2h(limit=limit, max_age_hours=age)


if __name__ == "__main__":
    main()
