"""Classify episode-binding pairs over every optimal assignment of one namespace.

An assignment is optimal when it pairs as many episodes as possible and, among
those, has the most facility-consistent pairs and then the most pairs on the
earliest label days.  The classification avoids
enumeration: it solves one assignment problem, then reads the family of optimal
solutions from zero-cost cycles of the residual graph.
"""

from collections import deque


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


def enumerate_reference(adjacency, merit):
    """Exhaustive counterpart of classify() for small namespaces."""
    episodes = list(adjacency)
    seen = {e: set() for e in episodes}
    days = sorted({merit[e, b][1] for e in episodes for b in adjacency[e]})
    zero = (0,) * (len(days) + 1)
    best = (-1, zero)

    def visit(i, used, picked, score):
        nonlocal best
        if i == len(episodes):
            key = (len(used), score)
            if key < best:
                return
            if key > best:
                best = key
                for values in seen.values():
                    values.clear()
            for e, b in zip(episodes, picked):
                seen[e].add(b)
            return
        e = episodes[i]
        visit(i + 1, used, picked + [None], score)
        for b in adjacency[e]:
            if b not in used:
                good, day = merit[e, b]
                bonus = (int(good),) + tuple(int(d == day) for d in days)
                visit(i + 1, used | {b}, picked + [b], tuple(map(sum, zip(score, bonus))))

    visit(0, frozenset(), [], zero)
    return {e: seen[e] - {None} for e in episodes}, {e: None in seen[e] for e in episodes}
