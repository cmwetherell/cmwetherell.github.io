"""
Monte Carlo of the FIDE World Blitz Championship: a 19-round Swiss, then a
knockout for the top four (1 v 4, 2 v 3) with 4-game matches and an armageddon
game if a match is level.

    python chessSim/scrapeWorldRapid.py --tnr 1562609 --out chessSim/data/worldBlitz2026.json
    python chessSim/simWorldBlitz.py -n 3000 [--elo]

Uses the players' FIDE blitz ratings. White's edge, the draw rate and how much a
rating gap is really worth are fitted to the 2024 and 2025 World Blitz games
(plus this event's own as they come in); --elo keeps plain Elo gaps instead.
"""

import argparse
from collections import Counter
import json
from multiprocessing import Pool
import os
import random
import time

from simWorldRapid import (DATA, _armageddon, _play, build_context, finish_swiss, fit_model,
                           load_state, tiebreaks)

FOLDER = os.path.dirname(DATA)
PAST = ["worldBlitz2024.json", "worldBlitz2025.json"]


def load(name):
    with open(os.path.join(FOLDER, name)) as f:
        return json.load(f)


def match(a, b, rating, params, rng):
    """Four games, a (the higher seed) having White in games 1 and 3."""
    lead = 0
    for g in range(4):
        w, l = (a, b) if g % 2 == 0 else (b, a)
        r = _play(w, l, rating, params, rng) - 1
        lead += r if w == a else -r
    return a if lead > 0 else b if lead < 0 else _armageddon(a, b, rating, params, rng)


_CTX = {}


def _init(ctx):
    _CTX.update(ctx)


def simulate_one(seed):
    """Returns (champion, finalists, top four in Swiss order, Swiss scores of the top four)."""
    rng = random.Random(seed)
    rating, params = _CTX["rating"], _CTX["params"]
    by_id, log = finish_swiss(_CTX, rng)
    ids = list(by_id)
    rng.shuffle(ids)                                         # drawing of lots
    ids.sort(key=lambda i: -by_id[i].score)
    cut = by_id[ids[3]].score
    ids = [i for i in ids if by_id[i].score >= cut]
    ids.sort(key=lambda i: (by_id[i].score, *tiebreaks(i, by_id, log, rating, _CTX["rounds"])),
             reverse=True)
    q = ids[:4]
    final = [match(q[0], q[3], rating, params, rng), match(q[1], q[2], rating, params, rng)]
    final.sort(key=q.index)
    return match(*final, rating, params, rng), final, q, [by_id[i].score for i in q]


def main():
    ap = argparse.ArgumentParser(description="World Blitz Championship simulator")
    ap.add_argument("-n", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    ap.add_argument("--elo", action="store_true", help="plain Elo rating gaps, not calibrated")
    ap.add_argument("--out", help="write all counts to this JSON file")
    args = ap.parse_args()

    data = load("worldBlitz2026.json")
    games = [g for d in [data] + [load(p) for p in PAST] for g in load_state(d)[2]]
    ctx = build_context(data, params=fit_model(games, not args.elo))
    adv, _, _, scale = ctx["params"]
    print(f"{data['name']}: {ctx['done']}/{ctx['rounds']} rounds complete, "
          f"{len(ctx['active'])} players; model from {len(games)} blitz games: "
          f"White +{adv:.0f} Elo, rating gaps x{scale:.2f}")

    t = time.time()
    with Pool(args.workers, _init, (ctx,)) as pool:
        res = pool.map(simulate_one, range(args.seed, args.seed + args.n), chunksize=5)
    wins = Counter(r[0] for r in res)
    finals = Counter(i for r in res for i in r[1])
    top4 = Counter(i for r in res for i in r[2])
    info = {p["id"]: p for p in data["players"]}
    print(f"{args.n} simulations in {time.time() - t:.0f}s\n")
    print(f"{'':>2} {'Player':<28}{'Rtg':>5}{'Win %':>8}{'±':>5}{'Final %':>9}{'Top 4 %':>9}")
    for k, (i, c) in enumerate(wins.most_common(args.top), 1):
        p = c / args.n
        print(f"{k:>2} {info[i]['name']:<28}{info[i]['rating']:>5}{100 * p:>8.1f}"
              f"{196 * (p * (1 - p) / args.n) ** .5:>5.1f}{100 * finals[i] / args.n:>9.1f}"
              f"{100 * top4[i] / args.n:>9.1f}")
    n = args.n
    print(f"\nAverage Swiss score: 1st {sum(r[3][0] for r in res) / n / 2:.1f}, "
          f"4th {sum(r[3][3] for r in res) / n / 2:.1f}")
    if args.out:
        with open(args.out, "w") as f:
            json.dump({info[i]["name"]: [wins[i], finals[i], top4[i]] for i in top4}, f, indent=1)


if __name__ == "__main__":
    main()
