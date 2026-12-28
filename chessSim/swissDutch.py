"""
FIDE (Dutch) Swiss pairing engine for individual tournaments.

Implements C.04.3, effective 1 February 2026: absolute criteria C1-C4, PAB and
quality criteria C5-C21, the exchange / transposition order of Article 4, and
the colour allocation rules of Article 5.

How it works
------------
Brackets are paired top-down. Every criterion, and also every tie-break between
otherwise equal candidates (which MDPs to pair, number and choice of resident
exchanges, transposition order), is a sum over the pairs of the bracket. So each
one gets its own bit-field in an integer edge weight, most important first, and
"the first best candidate in FIDE order" is exactly the maximum weight matching.

Two matchings are needed per bracket: one that settles the moved-down players
(MDPs), and one for the remainder, whose original S1/S2 split depends on it.

    pair_round(players, last_round=False) -> ([(white_id, black_id), ...], bye_id)
"""

from collections import Counter
from dataclasses import dataclass, field
import random

import networkx as nx

UP, NONE, DOWN = 1, 0, -1

# Brackets are normally solved without looking at players two or more scoregroups
# down. Once this few are left there, C4 (the round must remain completable) can
# actually bind, so they are included.
FULL_LOOKAHEAD = 40


class PairingError(Exception):
    pass


@dataclass(slots=True)
class SwissPlayer:
    id: int                      # tournament pairing number (TPN)
    score: int = 0               # in HALF points
    opponents: set = field(default_factory=set)
    colors: list = field(default_factory=list)   # +1 white / -1 black, played games only
    float1: int = NONE           # float in the previous round
    float2: int = NONE           # float two rounds ago
    had_bye: bool = False        # may not receive the pairing-allocated bye
    # derived by _prepare()
    diff: int = 0
    double: bool = False
    side: int = 0                # colour preference: +1 white, -1 black, 0 none
    strength: int = 0            # 3 absolute, 2 strong, 1 mild, 0 none
    top: bool = False

    def copy(self):
        return SwissPlayer(self.id, self.score, set(self.opponents), list(self.colors),
                           self.float1, self.float2, self.had_bye)


def _prepare(p, top_threshold):
    c = p.colors
    p.diff = sum(c)
    p.double = len(c) > 1 and c[-1] == c[-2]
    p.side = (-1 if p.diff > 0 else 1) if p.diff else (-c[-1] if c else 0)
    if abs(p.diff) > 1 or p.double:
        p.strength = 3
        if p.double and abs(p.diff) <= 1:
            p.side = -c[-1]
    else:
        p.strength = 2 if p.diff else (1 if c else 0)
    p.top = top_threshold is not None and p.score > top_threshold


def _compatible(a, b):
    """Absolute criteria C1 and C3."""
    if b.id in a.opponents:
        return False
    return a.top or b.top or not (a.strength == b.strength == 3 and a.side == b.side)


# ---------------------------------------------------------------------------
# Bracket weights
# ---------------------------------------------------------------------------

class _Weights:
    """Quality-criteria edge weights for one bracket (mdps + residents)."""

    def __init__(self, cur, lower, bye_rank):
        self.cur = {p.id for p in cur}
        self.lower = {p.id for p in lower}
        self.b = (2 * (len(cur) + len(lower)) + 2).bit_length()
        self.digit = self._digits(cur)
        self.digit_low = self._digits(cur + lower)
        self.w_digit = self.b * len(self.digit)
        self.w_low = self.b * len(self.digit_low)
        # C9: (score of the bye player, {games played: digit}), or None
        self.bye_score, self.bye_rank = bye_rank or (None, {})
        self.w_bye = self.b * len(self.bye_rank)

    def _digits(self, players):
        return {s: 1 << (self.b * i) for i, s in enumerate(sorted({p.score for p in players}))}

    def __call__(self, p, q, completion):
        """Weight of pairing p with q, p being the higher ranked."""
        b = self.b
        in_cur = q.id in self.cur
        w = int(completion)                                      # C4 / C5
        # C6, C7: number of pairs, then scores of the downfloaters
        w = (w << b) | in_cur
        w = (w << self.w_digit) | (self.digit[p.score] if in_cur else 0)
        # C8: the same two, looking one bracket ahead
        in_low = q.id in self.lower
        w = (w << b) | in_low
        w = (w << self.w_low) | (self.digit_low[p.score] if in_low else 0)
        # C9: the player left over for the bye has the fewest unplayed games
        if self.w_bye:
            w <<= self.w_bye
            for x in (p, q):
                if x.id in self.cur and x.score == self.bye_score:
                    w += 1 << (b * self.bye_rank[len(x.colors)])
        if not in_cur:
            return w << (8 * b + 4 * self.w_digit)

        same = p.side == q.side and p.side != 0
        both_abs = p.strength == q.strength == 3
        dp, dq = abs(p.diff), abs(q.diff)
        c10 = (p.top or q.top) and dp > 1 and dq > 1 and same
        c11 = same and both_abs and ((p.double and q.double) or (p.double and dp < dq)
                                     or (q.double and dq < dp))
        c13 = same and min(p.strength, q.strength) >= 2 and not both_abs
        for bad in (c10, c11, same, c13):                        # C10-C13
            w = (w << b) | (not bad)

        up = p.score > q.score
        dig = self.digit
        for f in ("float1", "float2"):                           # C14-C17
            fp, fq = getattr(p, f), getattr(q, f)
            w = (w << b) + (fp == DOWN and not up) + (fq == DOWN)
            w = (w << b) | (not (up and fq == UP))
        for f in ("float1", "float2"):                           # C18-C21
            fp, fq = getattr(p, f), getattr(q, f)
            w <<= self.w_digit
            w += (dig[p.score] if fp == DOWN else 0) + (dig[q.score] if fq == DOWN else 0)
            w = (w << self.w_digit) | (0 if up and fq == UP else dig[p.score])
        return w


def _match(edges):
    """Maximum weight matching of {(i, j): weight} as a symmetric dict."""
    g = nx.Graph()
    g.add_weighted_edges_from((i, j, w) for (i, j), w in edges.items())
    m = {}
    for i, j in nx.max_weight_matching(g):
        m[i], m[j] = j, i
    return m


# ---------------------------------------------------------------------------
# Pairing one bracket
# ---------------------------------------------------------------------------

def _solve(mdps, residents, lower, others, bye_ids, bye_rank, completion):
    """
    Pair a bracket. `lower` / `others` are the next scoregroup and everyone below
    it; pass them only when they need to constrain the outcome. `bye_ids` are the
    players who may take the bye (an extra vertex 0), or None. `completion` means
    that everyone left in the round is present and must end up paired (C4).
    """
    cur = mdps + residents
    order = cur + lower + others                                 # ranking order
    weigh = _Weights(cur, lower, bye_rank)

    base = {}
    for i, p in enumerate(order):
        for q in order[i + 1:]:
            if _compatible(p, q):
                w = weigh(p, q, completion)
                if w:
                    base[p.id, q.id] = w
    if bye_ids:
        full = weigh.b * 10 + weigh.w_digit * 5 + weigh.w_low + weigh.w_bye
        base.update({(p.id, 0): 1 << full for p in order if p.id in bye_ids})

    pairs = []
    fixed = set()
    res_pos = {p.id: k for k, p in enumerate(residents)}

    # --- MDPs: which are paired (4.4), then with whom (transposition, 4.2)
    if mdps:
        m, r = len(mdps), len(residents)
        rb = (r + 1).bit_length()
        extra = m + m * rb
        mdp_pos = {p.id: k for k, p in enumerate(mdps)}
        edges = {}
        for (i, j), w in base.items():
            w <<= extra
            if i in mdp_pos and j in res_pos:
                k = mdp_pos[i]
                w += 1 << (m * rb + m - 1 - k)
                w += (r - res_pos[j]) << (rb * (m - 1 - k))
            edges[i, j] = w
        match = _match(edges)
        limbo = set()
        for p in mdps:
            q = match.get(p.id)
            if q in res_pos:
                pairs.append((p.id, q))
                fixed |= {p.id, q}
            else:
                limbo.add(p.id)
        base = {(i, j): w for (i, j), w in base.items()
                if i not in fixed and j not in fixed and not (i in limbo and j in res_pos)}
        remainder = [p.id for p in residents if p.id not in fixed]
        n_pairs = sum(match.get(i) in res_pos for i in remainder) // 2
    else:
        remainder = [p.id for p in residents]
        n_pairs = None

    # --- Homogeneous part: exchanges (4.3), then transposition (4.2)
    if n_pairs is None:
        n_pairs = len(remainder) // 2
        match = _remainder_match(base, remainder, n_pairs)
        got = sum(match.get(i) in res_pos for i in remainder) // 2
        if got != n_pairs:                       # fewer pairs possible: S1 is shorter
            match = _remainder_match(base, remainder, got)
    else:
        match = _remainder_match(base, remainder, n_pairs)

    cur_ids = {p.id for p in cur}
    for p in cur:
        q = match.get(p.id)
        if q in cur_ids and q != 0 and (q, p.id) not in pairs:
            pairs.append((p.id, q))
    paired = {x for pr in pairs for x in pr}
    return pairs, [p for p in cur if p.id not in paired]


def _remainder_match(base, remainder, n_pairs):
    r = len(remainder)
    pos = {x: k for k, x in enumerate(remainder)}
    b = (r * r + 2).bit_length()
    rb = (r + 1).bit_length()
    extra = b + b + (n_pairs + b) + r + r * rb
    edges = {}
    for (i, j), w in base.items():
        if i in pos and j in pos:
            k = pos[i]                                   # i is the S1 member of the pair
            in_s1 = k < n_pairs
            w = (w << b) | in_s1                         # fewest exchanges
            w = (w << b) | (r - k)                       # smallest BSN difference
            w = (w << (n_pairs + b)) | (((1 << n_pairs) - (1 << k)) if in_s1 else 0)
            w = (w << r) | (0 if in_s1 else 1 << (r - 1 - k))
            w = (w << (r * rb)) | ((r - pos[j]) << (rb * (r - 1 - k)))
        else:
            w <<= extra
        edges[i, j] = w
    return _match(edges)


def _next_bracket_ideal(floaters, lower):
    """
    Sufficient test for C8: can the next bracket pair every floater and leave at
    most one resident over? Greedy with restarts, so True is a proof and False
    just means the exact joint solve is needed.
    """
    if not floaters:
        return True                 # nothing for C8 to choose between
    parity = (len(floaters) + len(lower)) % 2
    rng = random.Random(0)
    for _ in range(12):
        pool = lower[:]
        rng.shuffle(pool)
        todo, spare = floaters + pool, parity
        n_float = len(floaters)
        while todo:
            p = todo.pop(0)
            q = next((x for x in reversed(todo) if _compatible(p, x)), None)
            if q is not None:
                todo.remove(q)
            elif spare and n_float <= 0:
                spare = 0
            else:
                break
            n_float -= 1
        else:
            return True
    return False


# ---------------------------------------------------------------------------
# Whole round
# ---------------------------------------------------------------------------

def _bye_score(players):
    """C5: lowest score at which someone can take the bye and the rest be paired."""
    for s in sorted({p.score for p in players}):
        ids = {p.id for p in players if p.score == s and not p.had_bye}
        if not ids:
            continue
        # the round is completable iff the tail is; widen until it is, or give up
        for size in (40, len(players)):
            tail = players[-size:]
            if not ids & {p.id for p in tail}:
                continue
            g = nx.Graph()
            g.add_nodes_from(p.id for p in tail)
            g.add_edges_from((p.id, q.id) for i, p in enumerate(tail)
                             for q in tail[i + 1:] if _compatible(p, q))
            if len(tail) % 2 == 0:              # one tail player is taken from above
                tail_ok = 1
            else:
                tail_ok = 0
            g.add_edges_from((0, i) for i in ids if i in g)
            if 2 * len(nx.max_weight_matching(g, maxcardinality=True)) >= len(g) - tail_ok:
                return s
    raise PairingError("no player can receive the bye")


def _try_round(players, full_lookahead):
    bye_ids = None
    bye_score = None
    if len(players) % 2:
        bye_score = _bye_score(players)
        bye_ids = {p.id for p in players if p.score == bye_score and not p.had_bye}

    groups = []
    for p in players:
        if groups and groups[-1][0].score == p.score:
            groups[-1].append(p)
        else:
            groups.append([p])

    pairs, mdps = [], []
    for g, residents in enumerate(groups):
        lower = groups[g + 1] if g + 1 < len(groups) else []
        others = [p for grp in groups[g + 2:] for p in grp]

        # With an even number below, a single downfloater must end up with the bye
        bye_rank = None
        if bye_ids and (len(lower) + len(others)) % 2 == 0:
            games = sorted({len(p.colors) for p in mdps + residents if p.score == bye_score},
                           reverse=True)
            if games:
                bye_rank = bye_score, {n: k for k, n in enumerate(games)}

        if len(others) <= FULL_LOOKAHEAD or full_lookahead:
            got, floaters = _solve(mdps, residents, lower, others, bye_ids, bye_rank, True)
            if bye_rank and len(floaters) != 1:
                # C9 only applies to a lone downfloater. C6 outranks it, so the
                # number of downfloaters is already right: solve again without C9.
                got, floaters = _solve(mdps, residents, lower, others, bye_ids, None, True)
        else:
            # The bye always lands within the lookahead of a full solve, so C9 is moot
            got, floaters = _solve(mdps, residents, [], [], None, None, False)
            if not _next_bracket_ideal(floaters, lower):
                got, floaters = _solve(mdps, residents, lower, [], None, None, False)
        mdps = floaters
        pairs += got

    bye = None
    if bye_ids is not None:
        if len(mdps) != 1 or mdps[0].id not in bye_ids:
            raise PairingError("bye could not be assigned")
        bye = mdps[0].id
    elif mdps:
        raise PairingError("round cannot be completed")
    return pairs, bye


def _white_first(p, q, initial_white_odd):
    """Article 5.2. p is the higher ranked; True if p gets White."""
    if p.side and q.side and p.side != q.side:
        return p.side == 1
    if p.strength != q.strength:
        return p.side == 1 if p.strength > q.strength else q.side == -1
    if p.strength == 3 and abs(p.diff) != abs(q.diff):
        return p.side == 1 if abs(p.diff) > abs(q.diff) else q.side == -1
    for x, y in zip(reversed(p.colors), reversed(q.colors)):
        if x != y:
            return x == -1
    if p.side:
        return p.side == 1
    return (p.id % 2 == 1) == initial_white_odd


def _pair_python(players):
    try:
        return _try_round(players, False)
    except PairingError:
        return _try_round(players, True)


def pair_round(players, last_round=False, rounds_played=None, initial_white_odd=True,
               solver=_pair_python):
    """
    Pair the next round. `players` are the SwissPlayers present in it.
    Returns ([(white, black), ...] in board order, bye player id or None).
    `solver` picks the implementation; swissDutchNative.solver is the fast one.
    """
    if rounds_played is None:
        rounds_played = max((len(p.colors) for p in players), default=0)
    players = sorted(players, key=lambda p: (-p.score, p.id))
    for p in players:
        # score is in half points, so "over 50% of the maximum" is score > rounds
        _prepare(p, rounds_played if last_round else None)

    pairs, bye = solver(players)

    by_id = {p.id: p for p in players}
    boards = []
    for i, j in pairs:
        p, q = sorted((by_id[i], by_id[j]), key=lambda x: (-x.score, x.id))
        boards.append(((-p.score, -q.score, p.id),
                       (p.id, q.id) if _white_first(p, q, initial_white_odd) else (q.id, p.id)))
    boards.sort()
    return [b for _, b in boards], bye


def apply_round(by_id, results, bye=None, bye_points=2):
    """
    Update players in place. `results`: iterable of (white, black, white_halfpoints)
    for games that were played. `bye`: id receiving the pairing-allocated bye.
    Players in neither are absent this round.
    """
    before = {i: p.score for i, p in by_id.items()}
    floats = dict.fromkeys(by_id, NONE)
    for w, b, r in results:
        pw, pb = by_id[w], by_id[b]
        pw.opponents.add(b)
        pb.opponents.add(w)
        pw.colors.append(1)
        pb.colors.append(-1)
        pw.score += r
        pb.score += 2 - r
        if before[w] != before[b]:
            hi, lo = (w, b) if before[w] > before[b] else (b, w)
            floats[hi], floats[lo] = DOWN, UP
    if bye is not None:
        by_id[bye].score += bye_points
        by_id[bye].had_bye = True
        floats[bye] = DOWN
    for i, p in by_id.items():
        p.float2, p.float1 = p.float1, floats[i]
