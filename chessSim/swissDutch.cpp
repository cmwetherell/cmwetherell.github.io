// Native version of the bracket pairing in swissDutch.py: same criteria, same
// weights, same result, roughly 50x faster. See that file for the explanation;
// swissDutchNative.py builds and calls this one.
//
// Weights are fixed-width multiword integers. Every bracket picks the number of
// 64-bit words it needs.

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <map>
#include <random>
#include <set>
#include <vector>

using std::vector;
typedef uint64_t u64;

namespace {

int bitlen(long x) { int b = 0; while (x) { ++b; x >>= 1; } return b; }

// ---------------------------------------------------------------------------
// Maximum weight matching in a general graph (primal-dual blossom, O(n^3))
// ---------------------------------------------------------------------------

struct Matcher {
    int n, W, nx, N, stamp = 0;
    vector<u64> weight;               // (n+1)^2 weights of W words, little endian
    vector<char> has;                 // edge present between original vertices
    struct Edge { int u, v; };        // u == 0: absent
    vector<Edge> g;                   // N x N
    vector<u64> lab;                  // N x W
    vector<int> match, slack, st, pa, S, vis, from;
    vector<vector<int>> flower;
    vector<int> q;
    size_t qh = 0;
    vector<u64> ta, tb, dl;

    Matcher(int n_, int W_) : n(n_), W(W_), nx(n_), N(2 * n_ + 2),
        weight((size_t)(n_ + 1) * (n_ + 1) * W_), has((n_ + 1) * (n_ + 1)),
        g((size_t)N * N, Edge{0, 0}), lab((size_t)N * W_), match(N), slack(N), st(N), pa(N),
        S(N), vis(N), from((size_t)N * (n_ + 1)), flower(N), ta(W_), tb(W_), dl(W_) {}

    u64* w(int u, int v) { return &weight[((size_t)u * (n + 1) + v) * W]; }
    u64* L(int u) { return &lab[(size_t)u * W]; }
    Edge& G(int u, int v) { return g[(size_t)u * N + v]; }
    int& F(int b, int x) { return from[(size_t)b * (n + 1) + x]; }

    int cmp(const u64* a, const u64* b) const {           // values are never negative
        for (int i = W - 1; i >= 0; --i) if (a[i] != b[i]) return a[i] < b[i] ? -1 : 1;
        return 0;
    }
    bool zero(const u64* a) const { for (int i = 0; i < W; ++i) if (a[i]) return false; return true; }
    void add(u64* a, const u64* b) {
        unsigned char c = 0;
        for (int i = 0; i < W; ++i) {
            unsigned __int128 t = (unsigned __int128)a[i] + b[i] + c;
            a[i] = (u64)t; c = (unsigned char)(t >> 64);
        }
    }
    void sub(u64* a, const u64* b) {
        unsigned char c = 0;
        for (int i = 0; i < W; ++i) {
            unsigned __int128 t = (unsigned __int128)a[i] - b[i] - c;
            a[i] = (u64)t; c = (t >> 64) ? 1 : 0;
        }
    }
    void halve(u64* a) {
        for (int i = 0; i < W; ++i) a[i] = (a[i] >> 1) | (i + 1 < W ? a[i + 1] << 63 : 0);
    }
    // slack of an edge: lab[u] + lab[v] - 2 w(u, v)
    void delta(const Edge& e, u64* out) {
        const u64 *a = L(e.u), *b = L(e.v), *c = w(e.u, e.v);
        __int128 carry = 0;
        u64 top = 0;
        for (int i = 0; i < W; ++i) {
            u64 c2 = (c[i] << 1) | top;
            top = c[i] >> 63;
            __int128 t = (__int128)a[i] + b[i] - c2 + carry;
            out[i] = (u64)t;
            carry = t >> 64;
        }
    }
    bool tight(const Edge& e) { delta(e, ta.data()); return zero(ta.data()); }
    bool less(const Edge& a, const Edge& b) {
        delta(a, ta.data()); delta(b, tb.data());
        return cmp(ta.data(), tb.data()) < 0;
    }

    void update_slack(int u, int x) { if (!slack[x] || less(G(u, x), G(slack[x], x))) slack[x] = u; }
    void set_slack(int x) {
        slack[x] = 0;
        for (int u = 1; u <= n; ++u)
            if (G(u, x).u && st[u] != x && S[st[u]] == 0) update_slack(u, x);
    }
    void push(int x) { if (x <= n) q.push_back(x); else for (int y : flower[x]) push(y); }
    void set_st(int x, int b) { st[x] = b; if (x > n) for (int y : flower[x]) set_st(y, b); }
    int get_pr(int b, int xr) {
        int pr = int(std::find(flower[b].begin(), flower[b].end(), xr) - flower[b].begin());
        if (pr % 2) {
            std::reverse(flower[b].begin() + 1, flower[b].end());
            return int(flower[b].size()) - pr;
        }
        return pr;
    }
    void set_match(int u, int v) {
        match[u] = G(u, v).v;
        if (u <= n) return;
        Edge e = G(u, v);
        int xr = F(u, e.u), pr = get_pr(u, xr);
        for (int i = 0; i < pr; ++i) set_match(flower[u][i], flower[u][i ^ 1]);
        set_match(xr, v);
        std::rotate(flower[u].begin(), flower[u].begin() + pr, flower[u].end());
    }
    void augment(int u, int v) {
        for (;;) {
            int xnv = st[match[u]];
            set_match(u, v);
            if (!xnv) return;
            set_match(xnv, st[pa[xnv]]);
            u = st[pa[xnv]]; v = xnv;
        }
    }
    int lca(int u, int v) {
        for (++stamp; u || v; std::swap(u, v)) {
            if (!u) continue;
            if (vis[u] == stamp) return u;
            vis[u] = stamp;
            u = st[match[u]];
            if (u) u = st[pa[u]];
        }
        return 0;
    }
    void add_blossom(int u, int top, int v) {
        int b = n + 1;
        while (b <= nx && st[b]) ++b;
        if (b > nx) ++nx;
        std::fill(L(b), L(b) + W, 0);
        S[b] = 0;
        match[b] = match[top];
        flower[b].assign(1, top);
        for (int x = u, y; x != top; x = st[pa[y]]) {
            flower[b].push_back(x); flower[b].push_back(y = st[match[x]]); push(y);
        }
        std::reverse(flower[b].begin() + 1, flower[b].end());
        for (int x = v, y; x != top; x = st[pa[y]]) {
            flower[b].push_back(x); flower[b].push_back(y = st[match[x]]); push(y);
        }
        set_st(b, b);
        for (int x = 1; x <= nx; ++x) G(b, x) = G(x, b) = Edge{0, 0};
        for (int x = 1; x <= n; ++x) F(b, x) = 0;
        for (int xs : flower[b]) {
            for (int x = 1; x <= nx; ++x)
                if (G(xs, x).u && (!G(b, x).u || less(G(xs, x), G(b, x)))) {
                    G(b, x) = G(xs, x); G(x, b) = G(x, xs);
                }
            for (int x = 1; x <= n; ++x) if (F(xs, x)) F(b, x) = xs;
        }
        set_slack(b);
    }
    void expand(int b) {
        for (int x : flower[b]) set_st(x, x);
        int xr = F(b, G(b, pa[b]).u), pr = get_pr(b, xr);
        for (int i = 0; i < pr; i += 2) {
            int xs = flower[b][i], xns = flower[b][i + 1];
            pa[xs] = G(xns, xs).u;
            S[xs] = 1; S[xns] = 0;
            slack[xs] = 0; set_slack(xns);
            push(xns);
        }
        S[xr] = 1; pa[xr] = pa[b];
        for (size_t i = pr + 1; i < flower[b].size(); ++i) { S[flower[b][i]] = -1; set_slack(flower[b][i]); }
        st[b] = 0;
    }
    bool found(Edge e) {
        int u = st[e.u], v = st[e.v];
        if (S[v] == -1) {
            pa[v] = e.u; S[v] = 1;
            int nu = st[match[v]];
            slack[v] = slack[nu] = 0;
            S[nu] = 0; push(nu);
        } else if (S[v] == 0) {
            int t = lca(u, v);
            if (!t) { augment(u, v); augment(v, u); return true; }
            add_blossom(u, t, v);
        }
        return false;
    }
    bool stage() {
        std::fill(S.begin(), S.begin() + nx + 1, -1);
        std::fill(slack.begin(), slack.begin() + nx + 1, 0);
        q.clear(); qh = 0;
        for (int x = 1; x <= nx; ++x)
            if (st[x] == x && !match[x]) { pa[x] = 0; S[x] = 0; push(x); }
        if (q.empty()) return false;
        vector<u64> t(W);
        for (;;) {
            while (qh < q.size()) {
                int u = q[qh++];
                if (S[st[u]] == 1) continue;
                for (int v = 1; v <= n; ++v)
                    if (has[u * (n + 1) + v] && st[u] != st[v]) {
                        if (S[st[v]] == 1) continue;         // slack to T nodes is never used
                        if (tight(G(u, v))) { if (found(G(u, v))) return true; }
                        else update_slack(u, st[v]);
                    }
            }
            bool any = false;
            auto take = [&](const u64* x) { if (!any || cmp(x, dl.data()) < 0) { std::copy(x, x + W, dl.begin()); any = true; } };
            for (int b = n + 1; b <= nx; ++b)
                if (st[b] == b && S[b] == 1) { std::copy(L(b), L(b) + W, t.begin()); halve(t.data()); take(t.data()); }
            for (int x = 1; x <= nx; ++x)
                if (st[x] == x && slack[x] && S[x] != 1) {
                    delta(G(slack[x], x), t.data());
                    if (S[x] == 0) halve(t.data());
                    take(t.data());
                }
            for (int u = 1; u <= n; ++u)
                if (S[st[u]] == 0 && (!any || cmp(L(u), dl.data()) <= 0)) return false;
            for (int u = 1; u <= n; ++u) {
                if (S[st[u]] == 0) sub(L(u), dl.data());
                else if (S[st[u]] == 1) add(L(u), dl.data());
            }
            for (int b = n + 1; b <= nx; ++b)
                if (st[b] == b) {
                    if (S[b] == 0) { add(L(b), dl.data()); add(L(b), dl.data()); }
                    else if (S[b] == 1) { sub(L(b), dl.data()); sub(L(b), dl.data()); }
                }
            q.clear(); qh = 0;
            for (int x = 1; x <= nx; ++x)
                if (st[x] == x && slack[x] && S[x] != 1 && st[slack[x]] != x && tight(G(slack[x], x)))
                    if (found(G(slack[x], x))) return true;
            for (int b = n + 1; b <= nx; ++b)
                if (st[b] == b && S[b] == 1 && zero(L(b))) expand(b);
        }
    }
    // Returns 0-based partner or -1. Set weight/has (1-based, symmetric) first.
    vector<int> solve() {
        const u64* best = nullptr;
        for (int u = 0; u <= n; ++u) st[u] = u;
        for (int u = 1; u <= n; ++u)
            for (int v = 1; v <= n; ++v) {
                F(u, v) = u == v ? u : 0;
                if (has[u * (n + 1) + v]) {
                    G(u, v) = Edge{u, v};
                    if (!best || cmp(best, w(u, v)) < 0) best = w(u, v);
                }
            }
        vector<int> out(n, -1);
        if (!best) return out;
        for (int u = 1; u <= n; ++u) std::copy(best, best + W, L(u));
        while (stage()) {}
        for (int u = 1; u <= n; ++u) out[u - 1] = match[u] - 1;
        return out;
    }
};

// ---------------------------------------------------------------------------
// Pairing
// ---------------------------------------------------------------------------

struct Player { int score, diff, dbl, side, strength, top, f1, f2, games, had_bye; };

struct Pairer {
    int n;
    const Player* p;
    const char* met;
    vector<char> ok;

    Pairer(int n_, const Player* p_, const char* met_) : n(n_), p(p_), met(met_), ok(n_ * n_) {
        for (int i = 0; i < n; ++i)
            for (int j = 0; j < n; ++j) {
                const Player &a = p[i], &b = p[j];
                ok[i * n + j] = i != j && !met[i * n + j] &&
                    (a.top || b.top || !(a.strength == 3 && b.strength == 3 && a.side == b.side));
            }
    }

    static void add_at(u64* w, int off, u64 val) {
        int i = off / 64, s = off % 64;
        unsigned __int128 v = (unsigned __int128)val << s;
        unsigned __int128 t = (unsigned __int128)w[i] + (u64)v;
        w[i] = (u64)t;
        u64 carry = (u64)(v >> 64) + (u64)(t >> 64);
        for (++i; carry; ++i) { t = (unsigned __int128)w[i] + carry; w[i] = (u64)t; carry = (u64)(t >> 64); }
    }

    struct Rank { int score = -1; std::map<int, int> pos; };        // C9

    // Quality weights of one bracket: a table of (offset, value) terms per edge.
    struct Quality {
        const Pairer& P;
        int nc, nl, b, wd, wl, bits;                // bits excludes the lead field
        std::map<int, int> dig, digl;
        const Rank& rank;
        const vector<int>& order;
        int o6, o7, o8a, o8b, o9, o10, o14, o18;

        Quality(const Pairer& P_, const vector<int>& order_, int nc_, int nl_, const Rank& r)
            : P(P_), nc(nc_), nl(nl_), rank(r), order(order_) {
            b = bitlen(2 * (nc + nl) + 2);
            std::set<int> s, sl;
            for (int i = 0; i < nc + nl; ++i) { int x = P.p[order[i]].score; if (i < nc) s.insert(x); sl.insert(x); }
            int k = 0; for (int x : s) dig[x] = b * k++;
            k = 0; for (int x : sl) digl[x] = b * k++;
            wd = b * (int)s.size(); wl = b * (int)sl.size();
            int o = 0;
            o18 = o; o += 4 * wd;
            o14 = o; o += 4 * b;
            o10 = o; o += 4 * b;
            o9 = o; o += b * (int)rank.pos.size();
            o8b = o; o += wl;
            o8a = o; o += b;
            o7 = o; o += wd;
            o6 = o; o += b;
            bits = o;
        }

        // positions i < j in ranking order; adds the weight at bit offset `base`
        void add(u64* w, int base, int i, int j, bool completion) const {
            const Player &p = P.p[order[i]], &q = P.p[order[j]];
            if (completion) add_at(w, base + bits, 1);
            bool cur = j < nc, low = j >= nc && j < nc + nl;
            if (cur) { add_at(w, base + o6, 1); add_at(w, base + o7 + dig.at(p.score), 1); }
            if (low) { add_at(w, base + o8a, 1); add_at(w, base + o8b + digl.at(p.score), 1); }
            if (!rank.pos.empty()) {
                if (i < nc && p.score == rank.score) add_at(w, base + o9 + b * rank.pos.at(p.games), 1);
                if (j < nc && q.score == rank.score) add_at(w, base + o9 + b * rank.pos.at(q.games), 1);
            }
            if (!cur) return;
            bool same = p.side == q.side && p.side, abs2 = p.strength == 3 && q.strength == 3;
            int dp = std::abs(p.diff), dq = std::abs(q.diff);
            bool c10 = (p.top || q.top) && dp > 1 && dq > 1 && same;
            bool c11 = same && abs2 && ((p.dbl && q.dbl) || (p.dbl && dp < dq) || (q.dbl && dq < dp));
            bool c13 = same && std::min(p.strength, q.strength) >= 2 && !abs2;
            add_at(w, base + o10 + 3 * b, !c10);
            add_at(w, base + o10 + 2 * b, !c11);
            add_at(w, base + o10 + b, !same);
            add_at(w, base + o10, !c13);
            bool up = p.score > q.score;
            for (int r = 0; r < 2; ++r) {
                int fp = r ? p.f2 : p.f1, fq = r ? q.f2 : q.f1, o = base + o14 + (r ? 0 : 2 * b);
                add_at(w, o + b, (fp == -1 && !up) + (fq == -1));
                add_at(w, o, !(up && fq == 1));
                o = base + o18 + (r ? 0 : 2 * wd);
                if (fp == -1) add_at(w, o + wd + dig.at(p.score), 1);
                if (fq == -1) add_at(w, o + wd + dig.at(q.score), 1);
                if (!(up && fq == 1)) add_at(w, o + dig.at(p.score), 1);
            }
        }
    };

    typedef vector<std::pair<int, int>> Pairs;

    // Mirrors _solve() in swissDutch.py. bye: eligible flags or null.
    void solve(const vector<int>& mdps, const vector<int>& res, const vector<int>& lower,
               const vector<int>& others, const vector<char>* bye, const Rank& rank,
               bool completion, Pairs& pairs, vector<int>& floaters) const {
        vector<int> order(mdps);
        order.insert(order.end(), res.begin(), res.end());
        order.insert(order.end(), lower.begin(), lower.end());
        order.insert(order.end(), others.begin(), others.end());
        int m = (int)mdps.size(), r = (int)res.size(), nc = m + r, N = (int)order.size();
        Quality Q(*this, order, nc, (int)lower.size(), rank);
        int V = N + (bye ? 1 : 0);
        const int spare = 16;
        vector<char> gone(N, 0), limbo(N, 0);

        auto allowed = [&](int i, int j) {
            if (gone[i] || gone[j] || !ok[order[i] * n + order[j]]) return false;
            if (limbo[i] && j >= m && j < nc) return false;
            return completion || j < nc + (int)lower.size();
        };
        // extra(w, i, j) fills the `bits` tie-break bits below the quality weight
        auto run = [&](int bits, auto extra) {
            int W = (Q.bits + bits + spare + 63) / 64;
            Matcher M(V, W);
            auto set = [&](int i, int j, u64* w) {
                std::copy(w, w + W, M.w(j + 1, i + 1));
                M.has[(i + 1) * (V + 1) + j + 1] = M.has[(j + 1) * (V + 1) + i + 1] = 1;
            };
            for (int i = 0; i < N; ++i)
                for (int j = i + 1; j < N; ++j)
                    if (allowed(i, j)) {
                        u64* w = M.w(i + 1, j + 1);
                        Q.add(w, bits, i, j, completion);
                        extra(w, i, j);
                        set(i, j, w);
                    }
            if (bye)
                for (int i = 0; i < N; ++i)
                    if (!gone[i] && (*bye)[order[i]]) {
                        u64* w = M.w(i + 1, N + 1);
                        add_at(w, bits + Q.bits, 1);
                        set(i, N, w);
                    }
            return M.solve();
        };

        auto is_res = [&](int j) { return j >= m && j < nc; };
        vector<char> paired(N, 0);
        vector<int> mt;
        int np = r / 2;
        bool know = false;
        if (m) {
            int rb = bitlen(r + 1);
            mt = run(m + m * rb, [&](u64* w, int i, int j) {
                if (i < m && is_res(j)) {
                    add_at(w, m * rb + m - 1 - i, 1);
                    add_at(w, rb * (m - 1 - i), r - (j - m));
                }
            });
            int cnt = 0;
            for (int i = 0; i < m; ++i) {
                if (mt[i] >= 0 && is_res(mt[i])) {
                    pairs.push_back({order[i], order[mt[i]]});
                    gone[i] = gone[mt[i]] = paired[i] = paired[mt[i]] = 1;
                } else limbo[i] = 1;
            }
            for (int j = m; j < nc; ++j) if (!gone[j] && mt[j] >= 0 && is_res(mt[j])) ++cnt;
            np = cnt / 2;
            know = true;
        }
        vector<int> pos(N, -1);
        int R = 0;
        for (int j = m; j < nc; ++j) if (!gone[j]) pos[j] = R++;
        if (!know) np = R / 2;
        for (;;) {
            int b = bitlen((long)R * R + 2), rb = bitlen(R + 1);
            int o5 = 0, o4 = R * rb, o3 = o4 + R, o2 = o3 + np + b, o1 = o2 + b;
            mt = run(o1 + b, [&](u64* w, int i, int j) {
                if (pos[i] < 0 || pos[j] < 0) return;
                int k = pos[i];
                add_at(w, o2, R - k);
                add_at(w, o5 + rb * (R - 1 - k), R - pos[j]);
                if (k < np) {
                    add_at(w, o1, 1);
                    for (int t = k; t < np; ++t) w[(o3 + t) / 64] |= 1ull << ((o3 + t) % 64);
                } else add_at(w, o4 + R - 1 - k, 1);
            });
            if (know) break;
            int cnt = 0;
            for (int j = m; j < nc; ++j) if (mt[j] >= 0 && is_res(mt[j])) ++cnt;
            know = true;
            if (cnt / 2 == np) break;
            np = cnt / 2;
        }
        for (int i = 0; i < nc; ++i)
            if (!gone[i] && mt[i] > i && mt[i] < nc) {
                pairs.push_back({order[i], order[mt[i]]});
                paired[i] = paired[mt[i]] = 1;
            }
        floaters.clear();
        for (int i = 0; i < nc; ++i) if (!paired[i]) floaters.push_back(order[i]);
    }

    bool next_ideal(const vector<int>& fl, const vector<int>& lower) const {
        if (fl.empty()) return true;
        int parity = (fl.size() + lower.size()) % 2;
        std::mt19937 rng(0);
        for (int a = 0; a < 12; ++a) {
            vector<int> pool(lower);
            for (size_t i = pool.size(); i > 1; --i) std::swap(pool[i - 1], pool[rng() % i]);
            vector<int> todo(fl);
            todo.insert(todo.end(), pool.begin(), pool.end());
            int spare = parity;
            size_t head = 0, nf = fl.size();
            vector<char> used(todo.size(), 0);
            bool good = true;
            for (; head < todo.size(); ++head) {
                if (used[head]) continue;
                size_t j = todo.size();
                while (--j > head) if (!used[j] && ok[todo[head] * n + todo[j]]) break;
                if (j > head) used[j] = 1;
                else if (spare && head >= nf) spare = 0;
                else { good = false; break; }
            }
            if (good) return true;
        }
        return false;
    }

    // bye_score < 0: nobody sits out. Returns false if the round cannot be completed.
    bool round(int bye_score, bool full, int lookahead, Pairs& pairs, int& bye) const {
        vector<vector<int>> groups;
        vector<char> can(n, 0);
        for (int i = 0; i < n; ++i) {
            if (groups.empty() || p[groups.back()[0]].score != p[i].score) groups.push_back({});
            groups.back().push_back(i);
            can[i] = p[i].score == bye_score && !p[i].had_bye;
        }
        const vector<char>* elig = bye_score >= 0 ? &can : nullptr;
        vector<int> mdps, fl;
        const vector<int> none;
        const Rank norank;
        for (size_t g = 0; g < groups.size(); ++g) {
            const vector<int>& res = groups[g];
            const vector<int>& lower = g + 1 < groups.size() ? groups[g + 1] : none;
            vector<int> others;
            for (size_t h = g + 2; h < groups.size(); ++h) others.insert(others.end(), groups[h].begin(), groups[h].end());
            Pairs got;
            if ((int)others.size() <= lookahead || full) {
                Rank rank;
                if (elig && (lower.size() + others.size()) % 2 == 0) {
                    std::set<int> games;
                    for (const vector<int>* v : {(const vector<int>*)&mdps, &res}) for (int i : *v) if (p[i].score == bye_score) games.insert(p[i].games);
                    int k = (int)games.size();
                    for (int x : games) rank.pos[x] = --k;
                    rank.score = bye_score;
                }
                solve(mdps, res, lower, others, elig, rank, true, got, fl);
                if (!rank.pos.empty() && fl.size() != 1) {
                    got.clear();
                    solve(mdps, res, lower, others, elig, norank, true, got, fl);
                }
            } else {
                solve(mdps, res, none, none, nullptr, norank, false, got, fl);
                if (!next_ideal(fl, lower)) {
                    got.clear();
                    solve(mdps, res, lower, none, nullptr, norank, false, got, fl);
                }
            }
            mdps = fl;
            pairs.insert(pairs.end(), got.begin(), got.end());
        }
        bye = -1;
        if (elig) {
            if (mdps.size() != 1 || !can[mdps[0]]) return false;
            bye = mdps[0];
            return true;
        }
        return mdps.empty();
    }
};

}  // namespace

// players: n rows of 10 ints (see struct Player) in ranking order; met: n x n flags.
// out: pairs of row numbers, higher ranked first. Returns the bye row, -1 for
// none, or -2 if the round cannot be paired.
extern "C" int dutch_pair(int n, const int* players, const char* met, int bye_score,
                          int lookahead, int* out) {
    Pairer P(n, reinterpret_cast<const Player*>(players), met);
    for (int full = 0; full < 2; ++full) {
        Pairer::Pairs pairs;
        int bye;
        if (P.round(bye_score, full, lookahead, pairs, bye)) {
            for (size_t k = 0; k < pairs.size(); ++k) { out[2 * k] = pairs[k].first; out[2 * k + 1] = pairs[k].second; }
            return bye;
        }
    }
    return -2;
}
