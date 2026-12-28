"""
Monte Carlo of the rest of the FIDE World Rapid Championship.

    python chessSim/scrapeWorldRapid.py          # refresh the snapshot
    python chessSim/simWorldRapid.py -n 1000     # simulate from it

Starts from the real standings, colours, floats and opponents, pairs every
remaining round with the FIDE Dutch engine in swissDutch.py, and settles ties
for first with the event's playoff.

Assumptions
-----------
* Pre-tournament FIDE rapid ratings, not updated for results so far.
* Expected score is the Elo formula plus a White edge. The White edge and the
  draw rate (which rises with playing strength) are fitted to the games already
  played in this event. With --calibrate, so is a factor on the rating gap:
  favourites have been scoring well below Elo expectation here.
* Rapid ratings are also used in the 3+2 playoff. A bidding armageddon is taken
  to be fair apart from rating.
"""

import argparse
from collections import Counter
import json
import math
from multiprocessing import Pool
import os
import random
import time

import numpy as np
from scipy.optimize import minimize

from swissDutch import SwissPlayer, apply_round, pair_round
from swissDutchNative import solver

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "worldRapid2026.json")


# ---------------------------------------------------------------------------
# Game model
# ---------------------------------------------------------------------------

def outcome_probs(rw, rb, params):
    """(P(white wins), P(draw), P(black wins)); works on floats or arrays."""
    adv, d0, d1, scale = params
    e = 1 / (1 + 10 ** ((scale * (rb - rw) - adv) / 400))
    peak = 1 / (1 + np.exp(-(d0 + d1 * ((rw + rb) / 2 - 2500) / 100)))
    draw = np.minimum(peak * 4 * e * (1 - e), 1.98 * np.minimum(e, 1 - e))
    return e - draw / 2, draw, 1 - e - draw / 2


def fit_model(games, fit_scale=False):
    """
    Fit (White edge, draw level, draw slope, rating-gap scale) to games given as
    (white rating, black rating, white halfpoints). The scale stays at 1, i.e.
    plain Elo, unless fit_scale is set.
    """
    g = np.array(games, float)

    def full(x):
        return tuple(float(v) for v in x) if fit_scale else (*(float(v) for v in x), 1.0)

    def nll(x):
        p = np.stack(outcome_probs(g[:, 0], g[:, 1], full(x)))
        idx = np.where(g[:, 2] == 2, 0, np.where(g[:, 2] == 1, 1, 2))
        # weak priors: +25 Elo for White, ~35% draws between equal 2500s
        prior = ((x[0] - 25) / 20) ** 2 / 2 + (x[1] + 0.6) ** 2 / 2 + ((x[2] - 0.2) / 0.3) ** 2 / 2
        if fit_scale:
            prior += ((x[3] - 1) / 0.3) ** 2 / 2
        return -np.log(np.clip(p[idx, np.arange(len(g))], 1e-9, None)).sum() + prior

    start = [25, -0.6, 0.2] + [1.0] * fit_scale
    return full(minimize(nll, start, method="Nelder-Mead", options={"maxiter": 4000}).x)


# ---------------------------------------------------------------------------
# Tournament state
# ---------------------------------------------------------------------------

def load_state(data, upto=None):
    """
    Replay the real rounds. Returns (players by id, per-player game log, games
    for fitting, pending games of a round that is still being played).
    """
    by_id = {p["id"]: SwissPlayer(p["id"]) for p in data["players"]}
    rating = {p["id"]: p["rating"] for p in data["players"]}
    log = {i: [] for i in by_id}            # opponents actually played
    fit = []
    for rnd in data["rounds"][:upto]:
        games = [g for g in rnd["games"] if g[2] is not None]
        if len(games) != len(rnd["games"]):
            return by_id, log, fit, rnd
        _apply(by_id, log, rnd, games)
        fit += [(rating[w], rating[b], r) for w, b, r in games if rating[w] and rating[b]]
    return by_id, log, fit, None


def _apply(by_id, log, rnd, games):
    apply_round(by_id, games, rnd.get("bye"))
    for w, b, _ in games:
        log[w].append(b)
        log[b].append(w)
    # forfeits and requested byes: points without a game, [id, halfpoints]
    for i, pts in rnd.get("unplayed", []):
        by_id[i].score += pts
        if pts:
            by_id[i].float1 = -1
        if pts >= 2:
            by_id[i].had_bye = True


def tiebreaks(i, by_id, log, rating, rounds):
    """Buchholz Cut 1, Buchholz, average rating of opponents Cut 1."""
    # an unplayed round counts as an opponent on the player's own score
    opp = sorted([by_id[o].score for o in log[i]] + [by_id[i].score] * (rounds - len(log[i])))
    aro = sorted(rating[o] for o in log[i])[1:]
    return sum(opp[1:]), sum(opp), sum(aro) / max(len(aro), 1)


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------

def _play(w, b, rating, params, rng):
    pw, pd, _ = outcome_probs(rating[w], rating[b], params)
    u = rng.random()
    return 2 if u < pw else 1 if u < pw + pd else 0


def _armageddon(a, b, rating, params, rng):
    p = 1 / (1 + 10 ** (params[3] * (rating[b] - rating[a]) / 400))
    return a if rng.random() < p else b


def playoff(tied, rating, params, rng):
    """`tied` in tiebreak order. Two players: 2x 3+2, then armageddon.
    Three or more: knockout of single armageddon games, top seeds getting byes."""
    if len(tied) == 2:
        a, b = tied if rng.random() < 0.5 else tied[::-1]
        diff = _play(a, b, rating, params, rng) - _play(b, a, rating, params, rng)
        return a if diff > 0 else b if diff < 0 else _armageddon(a, b, rating, params, rng)
    alive = list(tied)
    while len(alive) > 1:
        size = 1 << math.ceil(math.log2(len(alive)))
        byes = size - len(alive)
        play = alive[byes:]
        winners = [_armageddon(play[k], play[-1 - k], rating, params, rng) for k in range(len(play) // 2)]
        alive = [x for x in alive if x in alive[:byes] or x in winners]   # keep seeding order
    return alive[0]


_CTX = {}


def _init(ctx):
    _CTX.update(ctx)


def finish_swiss(ctx, rng):
    """Play out the remaining Swiss rounds. Returns (players by id, opponents played)."""
    rating, params, total = ctx["rating"], ctx["params"], ctx["rounds"]
    by_id = {i: p.copy() for i, p in ctx["by_id"].items()}
    log = {i: list(v) for i, v in ctx["log"].items()}
    active = ctx["active"]
    done = ctx["done"]

    if ctx["pending"]:
        rnd = ctx["pending"]
        games = [(w, b, _play(w, b, rating, params, rng) if r is None else r)
                 for w, b, r in rnd["games"]]
        _apply(by_id, log, rnd, games)
        done += 1
    for r in range(done, total):
        boards, bye = pair_round([by_id[i] for i in active], last_round=r == total - 1,
                                 rounds_played=r, solver=solver)
        games = [(w, b, _play(w, b, rating, params, rng)) for w, b in boards]
        _apply(by_id, log, {"bye": bye}, games)
    return by_id, log


def simulate_one(seed):
    rng = random.Random(seed)
    rating, params, total = _CTX["rating"], _CTX["params"], _CTX["rounds"]
    by_id, log = finish_swiss(_CTX, rng)

    top = max(p.score for p in by_id.values())
    tied = [i for i, p in by_id.items() if p.score == top]
    if len(tied) > 1:
        rng.shuffle(tied)                                    # drawing of lots
        tied.sort(key=lambda i: tiebreaks(i, by_id, log, rating, total), reverse=True)
        return playoff(tied, rating, params, rng), tied, top
    return tied[0], tied, top


def build_context(data, fit_scale=False, params=None):
    by_id, log, fit, pending = load_state(data)
    done = len(data["rounds"]) - (pending is not None)
    return {
        "by_id": by_id, "log": log, "pending": pending, "done": done,
        "rating": {p["id"]: p["rating"] for p in data["players"]},
        "active": [i for i in by_id if i not in set(data.get("withdrawn", []))],
        "rounds": data["total_rounds"], "params": params or fit_model(fit, fit_scale), "n_fit": len(fit),
    }


def fix_results(ctx, data, specs):
    """
    Force results in the round being played. specs: ["Carlsen=draw", "Sarana=win"],
    from that player's point of view.
    """
    points = {"win": 2, "draw": 1, "loss": 0}
    if specs and not ctx["pending"]:
        raise SystemExit("--fix needs a round that is paired but unfinished")
    for spec in specs:
        name, _, res = spec.partition("=")
        ids = [p["id"] for p in data["players"] if name.lower() in p["name"].lower()]
        if len(ids) != 1 or res not in points:
            raise SystemExit(f"--fix {spec!r}: need one matching player and win/draw/loss")
        game = next((g for g in ctx["pending"]["games"] if ids[0] in g[:2]), None)
        if game is None:
            raise SystemExit(f"--fix {spec!r}: not paired this round")
        value = points[res] if game[0] == ids[0] else 2 - points[res]
        if game[2] not in (None, value):
            raise SystemExit(f"--fix {spec!r}: contradicts a result already in or fixed")
        game[2] = value


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("-n", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--calibrate", action="store_true",
                    help="also fit how much a rating gap is worth in this event")
    ap.add_argument("--fix", action="append", default=[], metavar="NAME=win|draw|loss",
                    help="force a result in the current round (repeatable)")
    ap.add_argument("--out", help="write all win counts to this JSON file")
    args = ap.parse_args()

    with open(args.data) as f:
        data = json.load(f)
    ctx = build_context(data, args.calibrate)
    fix_results(ctx, data, args.fix)
    adv, d0, _, scale = ctx["params"]
    print(f"{data['name']}: {ctx['done']}/{ctx['rounds']} rounds complete"
          f"{', next round part-played or paired' if ctx['pending'] else ''}; "
          f"{len(ctx['active'])} players still in")
    print(f"Model fitted on {ctx['n_fit']} games: White +{adv:.0f} Elo, "
          f"{100 / (1 + math.exp(-d0)):.0f}% draws between equal 2500s, rating gaps x{scale:.2f}")

    t = time.time()
    with Pool(args.workers, _init, (ctx,)) as pool:
        res = pool.map(simulate_one, range(args.seed, args.seed + args.n), chunksize=5)

    wins = Counter(w for w, _, _ in res)
    shared = Counter(i for _, tied, _ in res for i in tied)
    info = {p["id"]: p for p in data["players"]}
    print(f"\n{args.n} simulations in {time.time() - t:.0f}s\n")
    print(f"{'':>2} {'Player':<28}{'Rtg':>5}{'Score':>7}{'Win %':>8}{'±':>5}{'Tied 1st+ %':>13}")
    for k, (i, c) in enumerate(wins.most_common(args.top), 1):
        p = c / args.n
        se = 196 * math.sqrt(p * (1 - p) / args.n)
        print(f"{k:>2} {info[i]['name']:<28}{info[i]['rating']:>5}{ctx['by_id'][i].score / 2:>7}"
              f"{100 * p:>8.1f}{se:>5.1f}{100 * shared[i] / args.n:>13.1f}")
    po = sum(len(tied) > 1 for _, tied, _ in res) / args.n
    print(f"\nPlayoff needed: {100 * po:.0f}%   Winning score: "
          + ", ".join(f"{s / 2:g}: {100 * c / args.n:.0f}%"
                      for s, c in sorted(Counter(x[2] for x in res).items())))
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"n": args.n, "seed": args.seed, "params": ctx["params"],
                       "wins": {info[i]["name"]: c for i, c in wins.most_common()}}, f, indent=1)


if __name__ == "__main__":
    main()
