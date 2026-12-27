"""
Snapshot the FIDE World Rapid Championship (players, ratings, every round's
pairings and results) from chess-results.com into data/worldRapid2026.json.

    python chessSim/scrapeWorldRapid.py [--tnr 1562607] [--out PATH]

A round that is paired but not finished is kept, with null results, so the
simulator uses its real pairings.
"""

import argparse
from io import StringIO
import json
import re

import pandas as pd
import requests

from simWorldRapid import DATA

URL = "https://s1.chess-results.com/tnr{tnr}.aspx?lan=1&zeilen=99999&turdet=YES&flag=30&art={art}&rd={rd}"

# result text -> (white halfpoints, black halfpoints, was it played)
RESULTS = {
    "1 - 0": (2, 0, True), "0 - 1": (0, 2, True), "½ - ½": (1, 1, True),
    "+ - -": (2, 0, False), "- - +": (0, 2, False), "- - -": (0, 0, False),
}


def half(text):
    """'5½' -> 11"""
    text = str(text).strip().replace(".0", "")
    return 2 * int(text.replace("½", "") or 0) + ("½" in text)


def tables(tnr, art, rd=0):
    r = requests.get(URL.format(tnr=tnr, art=art, rd=rd),
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    r.raise_for_status()
    return pd.read_html(StringIO(r.text)), r.text


def clean(name):
    return re.sub(r"\s*\*\)$", "", str(name)).strip()


def parse_players(tbls):
    t = max(tbls, key=len)
    return [{"id": int(r["No."]), "name": clean(r["Name"]), "rating": int(r["Rtg"]),
             "fed": r["FED"]} for _, r in t.iterrows()]


def parse_round(tbls):
    """Returns (round, {player: halfpoints before the round}) or None if not paired yet."""
    t = max(tbls, key=len)
    if t.shape[1] < 16 or len(t) < 10 or str(t.iloc[0, 0]) != "Bo.":
        return None
    rnd = {"games": [], "bye": None, "unplayed": [], "absent": []}
    before = {}
    for row in t.iloc[1:].itertuples(index=False):
        w, res, opp = int(row[1]), row[8], str(row[11]).strip()
        res = None if pd.isna(res) else str(res).strip()
        before[w] = half(row[7])
        if opp in ("bye", "not paired"):
            pts = half(res) if res else 0
            # the bye of a round in progress has no result yet
            if opp == "bye" and (pts == 2 or res is None):
                rnd["bye"] = w
            else:
                rnd["unplayed"].append([w, pts])
                if opp == "not paired":
                    rnd["absent"].append(w)
            continue
        b = int(row[15])
        before[b] = half(row[9])
        if not res:
            rnd["games"].append([w, b, None])
            continue
        if res not in RESULTS:
            raise ValueError(f"unknown result {res!r} on board {row[0]}")
        pw, pb, played = RESULTS[res]
        if played:
            rnd["games"].append([w, b, pw])
        else:
            rnd["unplayed"] += [[w, pw], [b, pb]]
    return rnd, before


def scrape(tnr):
    tbls, html = tables(tnr, 0)
    players = parse_players(tbls)
    total = int(re.search(r"Number of rounds</td>\s*<td[^>]*>\s*(\d+)", html).group(1))
    name = re.search(r"<h2>\s*(.*?)\s*</h2>", html, re.S)
    data = {"name": re.sub(r"<.*?>", "", name.group(1)) if name else "World Rapid", "tnr": tnr,
            "total_rounds": total, "players": players, "rounds": [], "withdrawn": []}
    score = {p["id"]: 0 for p in players}
    for rd in range(1, total + 1):
        parsed = parse_round(tables(tnr, 2, rd)[0])
        if parsed is None:
            break
        rnd, before = parsed
        # chess-results prints each player's points going into the round
        wrong = {i: (score[i], s) for i, s in before.items() if score[i] != s}
        if wrong:
            raise ValueError(f"round {rd}: replayed scores disagree with chess-results: {wrong}")
        for w, b, r in rnd["games"]:
            if r is not None:
                score[w] += r
                score[b] += 2 - r
        for i, pts in rnd["unplayed"]:
            score[i] += pts
        if rnd["bye"]:
            score[rnd["bye"]] += 2
        data["rounds"].append(rnd)
        data["withdrawn"] = rnd.pop("absent")       # as of the latest paired round
        if any(g[2] is None for g in rnd["games"]):
            break
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tnr", type=int, default=1562607)
    ap.add_argument("--out", default=DATA)
    args = ap.parse_args()
    data = scrape(args.tnr)
    with open(args.out, "w") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    done = sum(all(g[2] is not None for g in r["games"]) for r in data["rounds"])
    print(f"{data['name']}: {len(data['players'])} players, {done}/{data['total_rounds']} rounds "
          f"complete, {len(data['rounds'])} paired, absent: {data['withdrawn']}")


if __name__ == "__main__":
    main()
