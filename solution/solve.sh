#!/bin/bash
set -euo pipefail

python3 -I - "${DATA_DIR:-/app/data}" "${OUTPUT_FILE:-/app/output/reconciled_shipments.csv}" <<'PY'
import csv
import json
import sys
from collections import defaultdict, deque
from pathlib import Path

sys.setrecursionlimit(100000)


def lexicographic_scores(size, merit):
    """Fold (facility-consistent, label day) merits into one integer per pair.

    A larger total means: more facility-consistent pairs, then more pairs on
    the earliest label day, then on the next day, and so on.  size bounds the
    number of pairs.  Returns (scores, highest single score).
    """
    days = sorted({day for _, day in merit.values()})
    base, levels = size + 1, len(days)
    power = {day: base ** (levels - 1 - i) for i, day in enumerate(days)}
    scores = {pair: (base ** levels if good else 0) + power[day] for pair, (good, day) in merit.items()}
    return scores, base ** levels + (base ** (levels - 1) if levels else 0)


def solve_assignment(adjacency, score, top):
    """Return ({episode: binding or None}) for a lexicographically optimal assignment."""
    episodes = list(adjacency)
    big = (2 * len(episodes) + 2) * (top + 1)
    cost = {e: {b: top - score[e, b] for b in adjacency[e]} for e in episodes}
    owner, choice = {}, {}
    for root in episodes:
        dist, parent = {root: 0}, {}
        queue, queued = deque([root]), {root}
        best, best_end = big, (root, None)          # leave the root unmatched
        while queue:
            u = queue.popleft()
            queued.discard(u)
            du = dist[u]
            if u != root and choice.get(u) is not None and du + big < best:
                best, best_end = du + big, (u, None)  # u gives up its binding
            current = choice.get(u)
            for b, c in cost[u].items():
                if b == current:
                    continue
                nd = du + c
                holder = owner.get(b)
                if holder is None:
                    if nd < best:
                        best, best_end = nd, (u, b)
                    continue
                nd -= cost[holder][b]
                if nd < dist.get(holder, big * 4):
                    dist[holder] = nd
                    parent[holder] = (u, b)
                    if holder not in queued:
                        queued.add(holder)
                        queue.append(holder)
        # Walk back to the root, handing each binding to the previous episode.
        u, b = best_end
        node, take = u, b
        while True:
            previous = choice.get(node)
            if take is None:
                choice[node] = None
            else:
                choice[node] = take
                owner[take] = node
            if node == root:
                break
            via, binding = parent[node]
            # `node` held `binding`; hand it to `via`.
            if previous == binding and take is None:
                del owner[binding]
            node, take = via, binding
    return choice


def classify(adjacency, merit, structure=False):
    """Return (possible, can_skip) over all optimal assignments.

    adjacency maps each free episode to its unreserved eligible bindings and
    merit maps (episode, binding) to (facility-consistent, label day).  With
    structure=True a third value describes the optimal assignments as a graph:
    (names, pairs, required, mate, stay).  An assignment is optimal exactly when
    it uses listed pairs only and covers every required vertex; stay[e] is the
    vertex that stands for "episode e stays unpaired".
    """
    episodes = list(adjacency)
    if not episodes:
        return ({}, {}, ([], [], set(), [], {})) if structure else ({}, {})
    score, top = lexicographic_scores(len(episodes), {(e, b): merit[e, b] for e in episodes for b in adjacency[e]})
    choice = solve_assignment(adjacency, score, top)
    big = (2 * len(episodes) + 2) * (top + 1)
    index = {}
    for e in episodes:
        index["E", e] = len(index)
    for e in episodes:
        index["D", e] = len(index)              # private stand-in for "unmatched"
        for b in adjacency[e]:
            index.setdefault(("B", b), len(index))
    sink = len(index)
    arcs = [[] for _ in range(sink + 1)]
    for e in episodes:
        u = index["E", e]
        options = [(index["B", b], top - score[e, b], b) for b in adjacency[e]]
        options.append((index["D", e], big, None))
        for v, c, b in options:
            if choice[e] == b:
                arcs[v].append((u, -c))
                arcs[sink].append((v, 0))
            else:
                arcs[u].append((v, c))
    taken = {b for b in choice.values() if b is not None}
    for (kind, name), v in index.items():
        if (kind == "B" and name not in taken) or (kind == "D" and choice[name] is not None):
            arcs[v].append((sink, 0))

    # Feasible potentials: shortest distances from a virtual root to every node.
    dist = [0] * (sink + 1)
    queue, queued = deque(range(sink + 1)), [True] * (sink + 1)
    while queue:
        u = queue.popleft()
        queued[u] = False
        du = dist[u]
        for v, c in arcs[u]:
            if du + c < dist[v]:
                dist[v] = du + c
                if not queued[v]:
                    queued[v] = True
                    queue.append(v)
    tight = [[v for v, c in arcs[u] if dist[u] + c == dist[v]] for u in range(sink + 1)]

    component = strongly_connected(tight)
    possible, can_skip = {}, {}
    for e in episodes:
        u = index["E", e]
        cu = component[u]
        possible[e] = {
            b for b in adjacency[e]
            if choice[e] == b or component[index["B", b]] == cu
            and dist[u] + top - score[e, b] == dist[index["B", b]]
        }
        d = index["D", e]
        can_skip[e] = choice[e] is None or (component[d] == cu and dist[u] + big == dist[d])
    if not structure:
        return possible, can_skip

    # Complementary slackness on the arcs into the sink: a vertex below the
    # sink's potential is used by every optimum, one above it by none.
    names, place, pairs, required, stay = [], {}, [], set(), {}
    for key, v in index.items():
        if key[0] == "E" or dist[v] <= dist[sink]:
            place[key] = len(names)
            names.append(key)
            if key[0] == "E" or dist[v] < dist[sink]:
                required.add(place[key])
    mate = [-1] * len(names)
    for e in episodes:
        u = index["E", e]
        for key, c in [(("B", b), top - score[e, b]) for b in adjacency[e]] + [(("D", e), big)]:
            if key in place and dist[u] + c == dist[index[key]]:
                pairs.append((place["E", e], place[key]))
                if key[0] == "D":
                    stay[e] = place[key]
        key = ("D", e) if choice[e] is None else ("B", choice[e])
        mate[place["E", e]], mate[place[key]] = place[key], place["E", e]
    return possible, can_skip, (names, pairs, required, mate, stay)


def strongly_connected(graph):
    """Iterative Tarjan; returns a component label per node."""
    n = len(graph)
    order, low, label = [-1] * n, [0] * n, [-1] * n
    stack, counter, labels = [], 0, 0
    for start in range(n):
        if order[start] != -1:
            continue
        work = [(start, 0)]
        order[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack = None
        while work:
            u, i = work[-1]
            if i < len(graph[u]):
                work[-1] = (u, i + 1)
                v = graph[u][i]
                if order[v] == -1:
                    order[v] = low[v] = counter
                    counter += 1
                    stack.append(v)
                    work.append((v, 0))
                elif label[v] == -1:
                    low[u] = min(low[u], order[v])
            else:
                work.pop()
                if work:
                    p = work[-1][0]
                    low[p] = min(low[p], low[u])
                if low[u] == order[u]:
                    while True:
                        v = stack.pop()
                        label[v] = labels
                        if v == u:
                            break
                    labels += 1
    return label


def max_weight_matching(nvertex, edges):
    """Return (mate, dual, top) for integer-weight edges [(i, j, w), ...].

    mate[v] is the partner of v or -1.  dual[v] is twice the vertex dual and
    dual[b] for b >= nvertex the dual of blossom b.  parent[x] is the blossom
    that directly contains vertex or blossom x when the search stops, or -1.
    """
    nedge = len(edges)
    if not nedge:
        return [-1] * nvertex, [0] * (2 * nvertex), [-1] * (2 * nvertex)
    maxweight = max(w for _, _, w in edges)
    endpoint = [edges[p // 2][p % 2] for p in range(2 * nedge)]
    neighbend = [[] for _ in range(nvertex)]
    for k, (i, j, _) in enumerate(edges):
        neighbend[i].append(2 * k + 1)
        neighbend[j].append(2 * k)
    mate = [-1] * nvertex
    label = [0] * (2 * nvertex)
    labelend = [-1] * (2 * nvertex)
    inblossom = list(range(nvertex))
    blossomparent = [-1] * (2 * nvertex)
    blossomchilds = [None] * (2 * nvertex)
    blossombase = list(range(nvertex)) + [-1] * nvertex
    blossomendps = [None] * (2 * nvertex)
    bestedge = [-1] * (2 * nvertex)
    blossombestedges = [None] * (2 * nvertex)
    unusedblossoms = list(range(nvertex, 2 * nvertex))
    dualvar = [maxweight] * nvertex + [0] * nvertex
    allowedge = [False] * nedge
    queue = []

    def slack(k):
        i, j, wt = edges[k]
        return dualvar[i] + dualvar[j] - 2 * wt

    def leaves(b):
        if b < nvertex:
            return [b]
        found, stack = [], [b]
        while stack:
            t = stack.pop()
            if t < nvertex:
                found.append(t)
            else:
                stack.extend(blossomchilds[t])
        return found

    def assign_label(w, t, p):
        while True:
            b = inblossom[w]
            label[w] = label[b] = t
            labelend[w] = labelend[b] = p
            bestedge[w] = bestedge[b] = -1
            if t == 1:
                queue.extend(leaves(b))
                return
            base = blossombase[b]
            w, t, p = endpoint[mate[base]], 1, mate[base] ^ 1

    def scan_blossom(v, w):
        path, base = [], -1
        while v != -1 or w != -1:
            b = inblossom[v]
            if label[b] & 4:
                base = blossombase[b]
                break
            path.append(b)
            label[b] = 5
            if labelend[b] == -1:
                v = -1
            else:
                v = endpoint[labelend[b]]
                b = inblossom[v]
                v = endpoint[labelend[b]]
            if w != -1:
                v, w = w, v
        for b in path:
            label[b] = 1
        return base

    def add_blossom(base, k):
        v, w, _ = edges[k]
        bb, bv, bw = inblossom[base], inblossom[v], inblossom[w]
        b = unusedblossoms.pop()
        blossombase[b] = base
        blossomparent[b] = -1
        blossomparent[bb] = b
        blossomchilds[b] = path = []
        blossomendps[b] = endps = []
        while bv != bb:
            blossomparent[bv] = b
            path.append(bv)
            endps.append(labelend[bv])
            v = endpoint[labelend[bv]]
            bv = inblossom[v]
        path.append(bb)
        path.reverse()
        endps.reverse()
        endps.append(2 * k)
        while bw != bb:
            blossomparent[bw] = b
            path.append(bw)
            endps.append(labelend[bw] ^ 1)
            w = endpoint[labelend[bw]]
            bw = inblossom[w]
        label[b] = 1
        labelend[b] = labelend[bb]
        dualvar[b] = 0
        for v in leaves(b):
            if label[inblossom[v]] == 2:
                queue.append(v)
            inblossom[v] = b
        bestedgeto = {}
        for bv in path:
            if blossombestedges[bv] is None:
                lists = [[p // 2 for p in neighbend[v]] for v in leaves(bv)]
            else:
                lists = [blossombestedges[bv]]
            for candidates in lists:
                for k in candidates:
                    i, j, _ = edges[k]
                    if inblossom[j] == b:
                        i, j = j, i
                    bj = inblossom[j]
                    if bj != b and label[bj] == 1 and (bj not in bestedgeto or slack(k) < slack(bestedgeto[bj])):
                        bestedgeto[bj] = k
            blossombestedges[bv] = None
            bestedge[bv] = -1
        blossombestedges[b] = list(bestedgeto.values())
        bestedge[b] = -1
        for k in blossombestedges[b]:
            if bestedge[b] == -1 or slack(k) < slack(bestedge[b]):
                bestedge[b] = k

    def expand_blossom(b, endstage):
        for s in blossomchilds[b]:
            blossomparent[s] = -1
            if s < nvertex:
                inblossom[s] = s
            elif endstage and dualvar[s] == 0:
                expand_blossom(s, endstage)
            else:
                for v in leaves(s):
                    inblossom[v] = s
        if not endstage and label[b] == 2:
            entrychild = inblossom[endpoint[labelend[b] ^ 1]]
            j = blossomchilds[b].index(entrychild)
            if j & 1:
                j -= len(blossomchilds[b])
                jstep, endptrick = 1, 0
            else:
                jstep, endptrick = -1, 1
            p = labelend[b]
            while j != 0:
                label[endpoint[p ^ 1]] = 0
                label[endpoint[blossomendps[b][j - endptrick] ^ endptrick ^ 1]] = 0
                assign_label(endpoint[p ^ 1], 2, p)
                allowedge[blossomendps[b][j - endptrick] // 2] = True
                j += jstep
                p = blossomendps[b][j - endptrick] ^ endptrick
                allowedge[p // 2] = True
                j += jstep
            bv = blossomchilds[b][j]
            label[endpoint[p ^ 1]] = label[bv] = 2
            labelend[endpoint[p ^ 1]] = labelend[bv] = p
            bestedge[bv] = -1
            j += jstep
            while blossomchilds[b][j] != entrychild:
                bv = blossomchilds[b][j]
                if label[bv] == 1:
                    j += jstep
                    continue
                v = -1
                for v in leaves(bv):
                    if label[v] != 0:
                        break
                if label[v] != 0:
                    label[v] = 0
                    label[endpoint[mate[blossombase[bv]]]] = 0
                    assign_label(v, 2, labelend[v])
                j += jstep
        label[b] = labelend[b] = -1
        blossomchilds[b] = blossomendps[b] = None
        blossombase[b] = -1
        blossombestedges[b] = None
        bestedge[b] = -1
        unusedblossoms.append(b)

    def augment_blossom(b, v):
        t = v
        while blossomparent[t] != b:
            t = blossomparent[t]
        if t >= nvertex:
            augment_blossom(t, v)
        i = j = blossomchilds[b].index(t)
        if i & 1:
            j -= len(blossomchilds[b])
            jstep, endptrick = 1, 0
        else:
            jstep, endptrick = -1, 1
        while j != 0:
            j += jstep
            t = blossomchilds[b][j]
            p = blossomendps[b][j - endptrick] ^ endptrick
            if t >= nvertex:
                augment_blossom(t, endpoint[p])
            j += jstep
            t = blossomchilds[b][j]
            if t >= nvertex:
                augment_blossom(t, endpoint[p ^ 1])
            mate[endpoint[p]] = p ^ 1
            mate[endpoint[p ^ 1]] = p
        blossomchilds[b] = blossomchilds[b][i:] + blossomchilds[b][:i]
        blossomendps[b] = blossomendps[b][i:] + blossomendps[b][:i]
        blossombase[b] = blossombase[blossomchilds[b][0]]

    def augment_matching(k):
        v, w, _ = edges[k]
        for s, p in ((v, 2 * k + 1), (w, 2 * k)):
            while True:
                bs = inblossom[s]
                if bs >= nvertex:
                    augment_blossom(bs, s)
                mate[s] = p
                if labelend[bs] == -1:
                    break
                t = endpoint[labelend[bs]]
                bt = inblossom[t]
                s = endpoint[labelend[bt]]
                j = endpoint[labelend[bt] ^ 1]
                if bt >= nvertex:
                    augment_blossom(bt, j)
                mate[j] = labelend[bt]
                p = labelend[bt] ^ 1

    for _ in range(nvertex):
        label[:] = [0] * (2 * nvertex)
        bestedge[:] = [-1] * (2 * nvertex)
        blossombestedges[nvertex:] = [None] * nvertex
        allowedge[:] = [False] * nedge
        queue[:] = []
        for v in range(nvertex):
            if mate[v] == -1 and label[inblossom[v]] == 0:
                assign_label(v, 1, -1)
        augmented = False
        while True:
            while queue and not augmented:
                v = queue.pop()
                for p in neighbend[v]:
                    k = p // 2
                    w = endpoint[p]
                    if inblossom[v] == inblossom[w]:
                        continue
                    kslack = 0
                    if not allowedge[k]:
                        kslack = slack(k)
                        if kslack <= 0:
                            allowedge[k] = True
                    if allowedge[k]:
                        if label[inblossom[w]] == 0:
                            assign_label(w, 2, p ^ 1)
                        elif label[inblossom[w]] == 1:
                            base = scan_blossom(v, w)
                            if base >= 0:
                                add_blossom(base, k)
                            else:
                                augment_matching(k)
                                augmented = True
                                break
                        elif label[w] == 0:
                            label[w] = 2
                            labelend[w] = p ^ 1
                    elif label[inblossom[w]] == 1:
                        b = inblossom[v]
                        if bestedge[b] == -1 or kslack < slack(bestedge[b]):
                            bestedge[b] = k
                    elif label[w] == 0:
                        if bestedge[w] == -1 or kslack < slack(bestedge[w]):
                            bestedge[w] = k
            if augmented:
                break
            deltatype, delta = 1, min(dualvar[:nvertex])
            deltaedge = deltablossom = -1
            for v in range(nvertex):
                if label[inblossom[v]] == 0 and bestedge[v] != -1:
                    d = slack(bestedge[v])
                    if d < delta:
                        delta, deltatype, deltaedge = d, 2, bestedge[v]
            for b in range(2 * nvertex):
                if blossomparent[b] == -1 and label[b] == 1 and bestedge[b] != -1:
                    d = slack(bestedge[b]) // 2
                    if d < delta:
                        delta, deltatype, deltaedge = d, 3, bestedge[b]
            for b in range(nvertex, 2 * nvertex):
                if blossombase[b] >= 0 and blossomparent[b] == -1 and label[b] == 2 and dualvar[b] < delta:
                    delta, deltatype, deltablossom = dualvar[b], 4, b
            for v in range(nvertex):
                side = label[inblossom[v]]
                if side == 1:
                    dualvar[v] -= delta
                elif side == 2:
                    dualvar[v] += delta
            for b in range(nvertex, 2 * nvertex):
                if blossombase[b] >= 0 and blossomparent[b] == -1:
                    if label[b] == 1:
                        dualvar[b] += delta
                    elif label[b] == 2:
                        dualvar[b] -= delta
            if deltatype == 1:
                break
            if deltatype == 2:
                allowedge[deltaedge] = True
                i, j, _ = edges[deltaedge]
                if label[inblossom[i]] == 0:
                    i, j = j, i
                queue.append(i)
            elif deltatype == 3:
                allowedge[deltaedge] = True
                queue.append(edges[deltaedge][0])
            else:
                expand_blossom(deltablossom, False)
        if not augmented:
            break
        for b in range(nvertex, 2 * nvertex):
            if blossomparent[b] == -1 and blossombase[b] >= 0 and label[b] == 1 and dualvar[b] == 0:
                expand_blossom(b, True)
    return [endpoint[p] if p >= 0 else -1 for p in mate], dualvar, blossomparent


def cover_tests(count, rows, mate, optional):
    """Which tight pairs and which exposures keep every required vertex covered.

    rows[v] lists the tight neighbours of v.  Vertices in `optional` may stay
    exposed; every other vertex must be covered.  mate is one valid matching,
    or None to have one built here.
    Returns (pairs, exposable): every usable (u, v) with u < v, and the optional
    vertices some valid matching leaves exposed.
    """
    # Each optional vertex gets a private stand-in; being matched to it means "exposed".
    twin = {}
    adjacency = [list(rows[v]) for v in range(count)]
    for v in sorted(optional):
        twin[v] = len(adjacency)
        adjacency[v].append(twin[v])
        adjacency.append([v])
    total = len(adjacency)
    base_mate = (list(mate) if mate else [-1] * count) + [-1] * (total - count)
    removed = [False] * total

    def augment(root, match):
        """Edmonds search from an exposed root; flips an augmenting path if any."""
        parent = [-1] * total
        base = list(range(total))
        used = [False] * total
        used[root] = True
        queue = deque([root])

        def lca(a, b):
            seen = set()
            while True:
                a = base[a]
                seen.add(a)
                if match[a] == -1:
                    break
                a = parent[match[a]]
            while True:
                b = base[b]
                if b in seen:
                    return b
                b = parent[match[b]]

        def mark(v, b, child, inside):
            while base[v] != b:
                inside.add(base[v])
                inside.add(base[match[v]])
                parent[v] = child
                child = match[v]
                v = parent[match[v]]

        while queue:
            v = queue.popleft()
            for to in adjacency[v]:
                if removed[to] or base[v] == base[to] or match[v] == to:
                    continue
                if to == root or (match[to] != -1 and parent[match[to]] != -1):
                    current = lca(v, to)
                    inside = set()
                    mark(v, current, to, inside)
                    mark(to, current, v, inside)
                    for i in range(total):
                        if base[i] in inside:
                            base[i] = current
                            if not used[i]:
                                used[i] = True
                                queue.append(i)
                elif parent[to] == -1:
                    parent[to] = v
                    if match[to] >= count:      # give up a stand-in: it may stay exposed
                        match[match[to]] = -1
                        match[to] = -1
                    if match[to] == -1:
                        while to != -1:
                            before = parent[to]
                            after = match[before]
                            match[to], match[before] = before, to
                            to = after
                        return True
                    used[match[to]] = True
                    queue.append(match[to])
        return False

    for v, t in twin.items():
        if base_mate[v] == -1:
            base_mate[v], base_mate[t] = t, v
    for v in range(count):
        if base_mate[v] == -1:
            augment(v, base_mate)
    assert all(base_mate[v] != -1 for v in range(count))

    pairs, exposable = set(), set()
    for v in range(count):
        if v < base_mate[v] < count:
            pairs.add((v, base_mate[v]))
        elif base_mate[v] >= count:
            exposable.add(v)

    def attempt(u, v):
        match = list(base_mate)
        orphans = [match[x] for x in (u, v) if 0 <= match[x] < count]
        for x in (u, v):
            if match[x] != -1:
                match[match[x]] = -1
                match[x] = -1
            removed[x] = True
        fine = all(match[o] != -1 or augment(o, match) for o in orphans)
        removed[u] = removed[v] = False
        if fine:  # every pair of the repaired matching is usable too
            for a in range(count):
                if a < match[a] < count:
                    pairs.add((a, match[a]))
                elif match[a] >= count:
                    exposable.add(a)
        return fine

    for u in range(count):
        for v in rows[u]:
            if u < v and (u, v) not in pairs and attempt(u, v):
                pairs.add((u, v))
    for u, t in twin.items():
        if u not in exposable and attempt(u, t):
            exposable.add(u)
    return pairs, exposable


def alternating_search(root, match, neighbours, stand_in):
    """Edmonds search from an exposed root over a graph given by neighbours().

    match maps matched vertices to their partners.  A partner for which
    stand_in() holds may be abandoned.  Flips an augmenting path if one exists.
    """
    parent, base, tree, outer = {}, {}, {root}, {root}
    queue = deque([root])

    def top(x):
        return base.get(x, x)

    def lca(a, c):
        seen = set()
        while True:
            a = top(a)
            seen.add(a)
            if match.get(a) is None:
                break
            a = parent[match[a]]
        while True:
            c = top(c)
            if c in seen:
                return c
            c = parent[match[c]]

    def mark(v, stem, child, ring):
        while top(v) != stem:
            ring.add(top(v))
            ring.add(top(match[v]))
            parent[v] = child
            child = match[v]
            v = parent[match[v]]

    while queue:
        v = queue.popleft()
        for to in neighbours(v):
            if top(v) == top(to) or match.get(v) == to:
                continue
            if to == root or (match.get(to) is not None and match[to] in parent):
                stem, ring = lca(v, to), set()
                mark(v, stem, to, ring)
                mark(to, stem, v, ring)
                for i in list(tree):
                    if top(i) in ring:
                        base[i] = stem
                        if i not in outer:
                            outer.add(i)
                            queue.append(i)
            elif to not in parent:
                parent[to] = v
                other = match.get(to)
                if other is not None and stand_in(other):
                    del match[other]
                    del match[to]
                    other = None
                if other is None:
                    while to is not None:
                        before = parent[to]
                        after = match.get(before)
                        match[to], match[before] = before, to
                        to = after
                    return True
                tree.update((to, other))
                outer.add(other)
                queue.append(other)
    return False


def pick_in_order(count, by_level, required, mate, chain, inside, order, stay):
    """Fix one optimal assignment choice by choice.

    The optimal assignments are the matchings that use the tight pairs in
    by_level, cover every vertex in `required`, and leave exactly one vertex of
    each blossom in `inside` to the outside.  order lists (episode, options);
    each episode takes its first option that some optimal assignment still
    allows together with all earlier choices.  The option None means "stay
    unpaired"; stay[e] names the vertex that stands for it, if there is one.
    Returns {episode: chosen option}.
    """
    def twin(v):
        return -v - 1

    def top(v):
        return chain[v][-1] if v >= 0 and chain[v] else v

    def node(v, level):
        i = chain[v].index(level)
        return chain[v][i - 1] if i else v

    links = {}
    for u, v in by_level.get(None, ()):
        links.setdefault(top(u), {}).setdefault(top(v), []).append((u, v))
        links.setdefault(top(v), {}).setdefault(top(u), []).append((v, u))
    for v in range(count):
        if v not in required:
            links.setdefault(top(v), {}).setdefault(twin(v), []).append((v, twin(v)))
            links.setdefault(twin(v), {}).setdefault(top(v), []).append((twin(v), v))
    match = {}
    for v in range(count):
        if mate[v] == -1:
            assert v not in required
            match[top(v)], match[twin(v)] = twin(v), top(v)
        elif top(mate[v]) != top(v):
            match[top(v)] = top(mate[v])

    children = {b: sorted({node(v, b) for v in members}) for b, members in inside.items()}
    forced, fixed, memo, removed = {}, {}, {}, set()

    def can_exit(b, x):
        """Can vertex x be the one vertex of blossom b that looks outside?"""
        key = (b, x)
        known = memo.setdefault(chain[x][-1], {})
        if key not in known:
            known[key] = exit_check(b, x)
        return known[key]

    def exit_check(b, x):
        if forced.get(b, x) != x:
            return False
        first = node(x, b)
        if first in inside and not can_exit(first, x):
            return False
        used = {first}
        for pair in fixed.get(b, ()):
            for y in pair:
                child = node(y, b)
                if child in used or (child in inside and not can_exit(child, y)):
                    return False
                used.add(child)
        rest = [c for c in children[b] if c not in used]
        around = {c: set() for c in rest}
        for u, v in by_level.get(b, ()):
            cu, cv = node(u, b), node(v, b)
            if cu in around and cv in around and (cu not in inside or can_exit(cu, u)) \
                    and (cv not in inside or can_exit(cv, v)):
                around[cu].add(cv)
                around[cv].add(cu)
        inner = {}
        return all(c in inner or alternating_search(c, inner, around.__getitem__, lambda z: False) for c in rest)

    def fits(x):
        return x < 0 or not chain[x] or can_exit(chain[x][-1], x)

    def joined(a, c):
        return any(fits(u) and fits(v) for u, v in links[a][c])

    def neighbours(a):
        return [c for c in links.get(a, ()) if c not in removed and joined(a, c)]

    def attempt(e, p):
        saved = (dict(match), dict(forced), {b: list(v) for b, v in fixed.items()}, set(removed))
        touched = [chain[x][-1] for x in (e, p) if x >= 0 and chain[x]]

        def forget():
            for b in touched:
                memo.pop(b, None)

        def undo():
            match.clear()
            match.update(saved[0])
            forced.clear()
            forced.update(saved[1])
            fixed.clear()
            fixed.update(saved[2])
            removed.clear()
            removed.update(saved[3])
            forget()
            return False

        shared = [b for b in (chain[e] if e >= 0 else ()) if p >= 0 and b in chain[p]]
        orphans = []
        if shared:
            fixed.setdefault(shared[0], []).append((e, p))
            forget()
            a = top(e)
            c = match.get(a)
            if a in removed and not can_exit(a, forced[a]):
                return undo()
            if c is not None and not joined(a, c):
                del match[a]
                del match[c]
                orphans = [a, c]
        else:
            for x in (e, p):
                for b in (chain[x] if x >= 0 else ()):
                    if forced.get(b, x) != x:
                        return undo()
                    forced[b] = x
            forget()
            if not (fits(e) and fits(p)):
                return undo()
            a, c = top(e), top(p)
            for x, y in ((a, c), (c, a)):
                other = match.pop(x, None)
                if other is not None and other != y:
                    del match[other]
                    orphans.append(other)
            removed.update((a, c))
        for x in orphans:
            if x >= 0 and x not in match and not alternating_search(x, match, neighbours, lambda z: z < 0):
                return undo()
        return True

    chosen = {}
    for e, options in order:
        if e in chosen:
            continue
        for option in options:
            p = option
            if option is None:
                p = stay.get(e, twin(e))
                if p < 0 and e in required:
                    continue
            if p in chosen or not attempt(e, p):
                continue
            chosen[e] = option
            if option is not None:
                chosen[p] = e
            break
        else:
            raise AssertionError("no option left")
    return chosen


def classify_general(episodes, bindings, links, cancels, choose=False, opened=None):
    """Return (possible_bindings, possible_partners, can_skip) over all optima.

    With choose=True a fourth value gives the proposed assignment: episodes
    from the oldest opened (opened maps episode -> opened_at; ties by ID) each
    take their first still-possible option: facility-consistent bindings,
    other bindings, reversal partners (each by ID), then staying unpaired.

    links maps (episode, binding) -> (facility-consistent, label day);
    cancels is a set of frozenset({episode, episode}).  An optimum leaves the
    fewest episodes unpaired, then has the most facility-consistent pairs, then
    the most binding pairs on the earliest label day, then on the next day, ...
    """
    names = list(episodes) + list(bindings)
    number = {name: i for i, name in enumerate(names)}
    score, top = lexicographic_scores(len(episodes), links)
    count, unit = len(names), (len(episodes) + 1) * (top + 1)
    weights = {}
    for (e, b), value in score.items():
        weights[number[e], number[b]] = unit + value
    for pair in cancels:
        a, c = sorted(number[x] for x in pair)
        weights[a, c] = 2 * unit
    edges = [(u, v, w) for (u, v), w in weights.items()]
    mate, dual, above = max_weight_matching(count, edges)

    # Optimal assignments are exactly the matchings that use tight pairs only,
    # cover every vertex with a positive dual, and leave exactly one vertex of
    # each positive-dual blossom to be matched outside it (or exposed).
    # chain[v]: the positive-dual blossoms around v, innermost first.
    chain, inside = [], {}
    for v in range(count):
        found, b = [], above[v]
        while b != -1:
            if dual[b] > 0:
                found.append(b)
                inside.setdefault(b, []).append(v)
            b = above[b]
        chain.append(found)

    def node(v, level):
        """The vertex or blossom that stands for v directly below `level`."""
        if level is None:
            return chain[v][-1] if chain[v] else v
        i = chain[v].index(level)
        return chain[v][i - 1] if i else v

    by_level = {}
    for u, v, w in edges:
        shared = [b for b in chain[u] if b in chain[v]]
        if dual[u] + dual[v] + 2 * sum(dual[b] for b in shared) == 2 * w:
            by_level.setdefault(shared[0] if shared else None, []).append((u, v))

    usable, exposable, exits = set(), set(), {b: set() for b in inside}

    # Outermost level: every positive-dual blossom acts as one vertex.
    tops = sorted({node(v, None) for v in range(count)})
    parent = {x: x for x in tops}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    outer = by_level.get(None, [])
    for u, v in outer:
        parent[find(node(u, None))] = find(node(v, None))
    groups, group_edges = {}, {}
    for x in tops:
        groups.setdefault(find(x), []).append(x)
    for u, v in outer:
        group_edges.setdefault(find(node(u, None)), []).append((u, v))
    for root, members in groups.items():
        local = {x: i for i, x in enumerate(members)}
        rows = [set() for _ in members]
        for u, v in group_edges.get(root, ()):
            a, c = local[node(u, None)], local[node(v, None)]
            rows[a].add(c)
            rows[c].add(a)
        start = [-1] * len(members)
        for x in members:
            for v in (inside[x] if x in inside else (x,)):
                if mate[v] != -1 and node(mate[v], None) != x:
                    assert start[local[x]] == -1
                    start[local[x]] = local[node(mate[v], None)]
        optional = {local[x] for x in members
                    if any(dual[v] == 0 for v in (inside[x] if x in inside else (x,)))}
        found, free = cover_tests(len(members), [sorted(r) for r in rows], start, optional)
        for u, v in group_edges.get(root, ()):
            a, c = local[node(u, None)], local[node(v, None)]
            if (min(a, c), max(a, c)) in found:
                usable.add((u, v))
                for x in (u, v):
                    if chain[x]:
                        exits[chain[x][-1]].add(x)
        for i in free:
            x = members[i]
            for v in (inside[x] if x in inside else (x,)):
                if dual[v] == 0:
                    exposable.add(v)
                    if x in inside:
                        exits[x].add(v)

    # Inside a blossom: for every vertex that can be its exit, the rest of the
    # blossom is matched perfectly, with inner blossoms again acting as vertices.
    for b in sorted(inside, key=lambda b: -len(inside[b])):
        assert exits[b]
        members = sorted({node(v, b) for v in inside[b]})
        local = {x: i for i, x in enumerate(members)}
        level_edges = by_level.get(b, [])
        for skip in sorted({node(v, b) for v in exits[b]}):
            if skip in inside:
                exits[skip].update(v for v in exits[b] if skip in chain[v])
            rest = [x for x in members if x != skip]
            place = {x: i for i, x in enumerate(rest)}
            rows = [set() for _ in rest]
            for u, v in level_edges:
                a, c = node(u, b), node(v, b)
                if a != skip and c != skip:
                    rows[place[a]].add(place[c])
                    rows[place[c]].add(place[a])
            found, _ = cover_tests(len(rest), [sorted(r) for r in rows], None, set())
            for u, v in level_edges:
                a, c = node(u, b), node(v, b)
                if a != skip and c != skip and (min(place[a], place[c]), max(place[a], place[c])) in found:
                    usable.add((u, v))
                    if a in inside:
                        exits[a].add(u)
                    if c in inside:
                        exits[c].add(v)

    possible = {e: set() for e in episodes}
    partners = {e: set() for e in episodes}
    for u, v in usable:
        u, v = min(u, v), max(u, v)
        if v < len(episodes):
            partners[names[u]].add(names[v])
            partners[names[v]].add(names[u])
        else:
            possible[names[u]].add(names[v])
    can_skip = {e: number[e] in exposable for e in episodes}
    if not choose:
        return possible, partners, can_skip
    opened = opened or {}
    order = [
        (number[e],
         [number[b] for b in sorted(possible[e], key=lambda b: (not links[e, b][0], b))]
         + [number[x] for x in sorted(partners[e])] + [None] * can_skip[e])
        for e in sorted(episodes, key=lambda e: (opened.get(e, ""), e))
    ]
    required = {v for v in range(count) if dual[v] > 0}
    picked = pick_in_order(count, by_level, required, mate, chain, inside, order, {})
    proposal = {e: None if picked[number[e]] is None else names[picked[number[e]]] for e in episodes}
    return possible, partners, can_skip, proposal


def read_csv(name):
    with (data_dir / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


data_dir, destination = map(Path, sys.argv[1:])
cutoff = json.loads((data_dir / "run.json").read_text(encoding="utf-8"))["cutoff"]
snapshots = {row["shipment_id"]: row for row in read_csv("snapshot.csv")}
ledger = {
    s: (int(row["last_seq"]), row["leg_id"], row["lifecycle"], row["lifecycle_at"], "SNAPSHOT")
    for s, row in snapshots.items()
}
with (data_dir / "queue.jsonl").open(encoding="utf-8") as source:
    for line in source:
        event = json.loads(line)
        s = event["shipment_id"]
        if s not in ledger or event["received_at"] > cutoff:
            continue
        if int(event["seq"]) > ledger[s][0]:
            ledger[s] = (int(event["seq"]), event["leg_id"], event["lifecycle"],
                         event["lifecycle_at"], event["event_id"])

bindings = {row["binding_id"]: row for row in read_csv("label_bindings.csv")}
labels, scopes = defaultdict(list), defaultdict(list)
for binding in bindings.values():
    if binding["published_at"] <= cutoff:
        labels[binding["carrier"], binding["tracking_code"]].append(binding)
for episode in read_csv("carrier_episodes.csv"):
    if episode["published_at"] <= cutoff:
        scopes[episode["carrier"], episode["tracking_code"]].append(episode)
confirmed = {
    row["episode_id"]: row["binding_id"]
    for row in read_csv("manifest.csv") if row["published_at"] <= cutoff
}
reserved = set(confirmed.values())
eligible, good, opened_at = {}, set(), {}
for namespace, episodes in scopes.items():
    for episode in episodes:
        e, opened = episode["episode_id"], episode["opened_at"]
        opened_at[e] = opened
        eligible[e] = {
            b["binding_id"] for b in labels[namespace]
            if b["valid_from"] <= opened and (not b["valid_to"] or opened < b["valid_to"])
        }
        good.update(
            (e, b) for b in eligible[e]
            if snapshots[bindings[b]["shipment_id"]]["origin_facility"] == episode["opened_facility"]
        )
free = {e: options - reserved for e, options in eligible.items() if e not in confirmed}
partners = {e: set() for e in free}
for row in read_csv("void_notices.csv"):
    a, c = row["episode_a"], row["episode_b"]
    if row["published_at"] <= cutoff and a in free and c in free:
        partners[a].add(c)
        partners[c].add(a)

# Episodes interact only through shared free bindings and void notices.
parent = {}


def find(x):
    while parent.setdefault(x, x) != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


for e in free:
    for b in free[e]:
        parent[find(("B", b))] = find(e)
    for other in partners[e]:
        parent[find(other)] = find(e)
components = defaultdict(list)
for e in free:
    components[find(e)].append(e)

resolved, exceptions, proposal = dict(confirmed), [], dict(confirmed)
for members in components.values():
    if any(partners[e] for e in members):
        used = sorted({b for e in members for b in free[e]})
        links = {(e, b): ((e, b) in good, bindings[b]["valid_from"][:10]) for e in members for b in free[e]}
        cancels = {frozenset((e, other)) for e in members for other in partners[e]}
        possible, undo, can_skip, picked = classify_general(members, used, links, cancels, choose=True, opened=opened_at)
    else:
        possible, can_skip, (names, pairs, required, mate, stay) = classify(
            {e: free[e] for e in members},
            {(e, b): ((e, b) in good, bindings[b]["valid_from"][:10]) for e in members for b in free[e]},
            structure=True)
        undo = {e: () for e in members}
        place = {name: i for i, name in enumerate(names)}
        order = [
            (place["E", e],
             [place["B", b] for b in sorted(possible[e], key=lambda b: ((e, b) not in good, b))]
             + [None] * can_skip[e])
            for e in sorted(members, key=lambda e: (opened_at[e], e))
        ]
        chosen = pick_in_order(
            len(names), {None: pairs}, required, mate, [()] * len(names), {}, order,
            {place["E", e]: v for e, v in stay.items()},
        )
        picked = {e: None if chosen[place["E", e]] is None else names[chosen[place["E", e]]][1] for e in members}
    proposal.update(picked)
    for e in members:
        if len(possible[e]) == 1 and not undo[e] and not can_skip[e]:
            resolved[e] = next(iter(possible[e]))
            continue
        if not eligible[e] and not partners[e]:
            reason = "NO_CANDIDATE"
        elif not possible[e] and not undo[e]:
            reason = "BLOCKED"
        elif not possible[e] and not can_skip[e]:
            reason = "REVERSED"
        else:
            reason = "AMBIGUOUS"
        exceptions.append((e, reason, "|".join(sorted(eligible[e])), "|".join(sorted(possible[e])),
                           "|".join(sorted(undo[e])), int(can_skip[e])))

revisions = {}
for scan in read_csv("carrier.csv"):
    if scan["published_at"] > cutoff or scan["episode_id"] not in resolved:
        continue
    previous = revisions.get(scan["scan_id"])
    if previous is None or int(scan["revision"]) > int(previous["revision"]):
        revisions[scan["scan_id"]] = scan
latest = {}
for scan_id, scan in revisions.items():
    if scan["action"] != "UPSERT":
        continue
    binding = bindings[resolved[scan["episode_id"]]]
    s = binding["shipment_id"]
    _, leg_id, lifecycle, lifecycle_at, _ = ledger[s]
    if lifecycle != "DISPATCHED" or binding["leg_id"] != leg_id or scan["occurred_at"] < lifecycle_at:
        continue
    key = (scan["occurred_at"], int(scan["carrier_event_seq"]))
    if s not in latest or key > latest[s][0]:
        latest[s] = (key, scan["status"], f"{scan_id}@{scan['revision']}", binding["binding_id"])

destination.parent.mkdir(parents=True, exist_ok=True)
with destination.open("w", encoding="utf-8", newline="") as output:
    writer = csv.writer(output)
    writer.writerow(("shipment_id", "leg_id", "status", "status_at", "evidence_id", "needs_update", "binding_id"))
    for s in sorted(ledger):
        _, leg_id, lifecycle, status_at, evidence = ledger[s]
        status, binding_id = ("IN_TRANSIT" if lifecycle == "DISPATCHED" else lifecycle), ""
        if s in latest:
            (status_at, _), status, evidence, binding_id = latest[s]
        writer.writerow((s, leg_id, status, status_at, evidence,
                         int(status != snapshots[s]["reported_status"]), binding_id))
with destination.with_name("unmatched_episodes.csv").open("w", encoding="utf-8", newline="") as output:
    writer = csv.writer(output)
    writer.writerow(("episode_id", "reason", "eligible_binding_ids", "possible_binding_ids",
                     "possible_reversal_ids", "can_be_unmatched"))
    writer.writerows(sorted(exceptions))
with destination.with_name("proposed_assignment.csv").open("w", encoding="utf-8", newline="") as output:
    writer = csv.writer(output)
    writer.writerow(("episode_id", "partner_id"))
    writer.writerows((e, proposal[e] or "") for e in sorted(eligible))
PY
