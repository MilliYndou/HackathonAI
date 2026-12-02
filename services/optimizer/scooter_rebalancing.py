"""Generate and optimize synthetic scooter rebalancing scenarios."""

from __future__ import annotations

import argparse
import heapq
import itertools
import json
import math
import random
import time
from dataclasses import dataclass

INF = float("inf")
CAPACITY = 10
V_MAX = 0.5
SERVICE_PER_SCOOTER = 0.25
W_MAKESPAN = 1.0
W_DIST = 2.0

SLOTS = ["MORNING", "DAY", "EVENING", "NIGHT"]
TRANSITIONS = [("MORNING", "DAY"), ("DAY", "EVENING"), ("EVENING", "NIGHT"), ("NIGHT", "MORNING")]
WINDOW_MIN = {
    ("MORNING", "DAY"): 120,
    ("DAY", "EVENING"): 120,
    ("EVENING", "NIGHT"): 120,
    ("NIGHT", "MORNING"): 300,
}

CONGESTION = {"MORNING": 0.9, "DAY": 0.7, "EVENING": 1.1, "NIGHT": 0.05}

ORIGIN_W = {
    "MORNING": dict(RES=5.0, HUB=1.0, UNI=0.5, BIZ=0.3, MALL=0.2, PARK=0.3, NIGHT=0.2),
    "DAY": dict(RES=0.5, HUB=3.0, UNI=3.0, BIZ=4.0, MALL=3.0, PARK=1.5, NIGHT=0.3),
    "EVENING": dict(RES=0.5, HUB=3.0, UNI=2.0, BIZ=4.0, MALL=3.0, PARK=2.0, NIGHT=1.5),
    "NIGHT": dict(RES=1.0, HUB=1.0, UNI=0.5, BIZ=0.5, MALL=1.0, PARK=2.0, NIGHT=4.0),
}
DEST_W = {
    "MORNING": dict(RES=0.3, HUB=4.0, UNI=3.0, BIZ=3.0, MALL=0.5, PARK=0.3, NIGHT=0.2),
    "DAY": dict(RES=0.5, HUB=1.0, UNI=1.0, BIZ=4.0, MALL=3.0, PARK=3.0, NIGHT=1.5),
    "EVENING": dict(RES=4.0, HUB=1.0, UNI=0.5, BIZ=0.5, MALL=1.0, PARK=2.0, NIGHT=3.0),
    "NIGHT": dict(RES=3.0, HUB=2.0, UNI=0.5, BIZ=0.5, MALL=0.5, PARK=1.0, NIGHT=1.0),
}

WEEKEND_ORIGIN_W = {
    "MORNING": dict(RES=3.0, HUB=1.5, UNI=1.0, BIZ=0.5, MALL=1.0, PARK=1.5, NIGHT=0.5),
    "DAY": dict(RES=1.0, HUB=2.5, UNI=1.5, BIZ=1.0, MALL=2.0, PARK=3.0, NIGHT=0.5),
    "EVENING": dict(RES=1.5, HUB=2.5, UNI=1.5, BIZ=1.0, MALL=2.0, PARK=3.0, NIGHT=2.0),
    "NIGHT": dict(RES=3.0, HUB=2.0, UNI=0.5, BIZ=0.5, MALL=1.0, PARK=1.0, NIGHT=2.0),
}
WEEKEND_DEST_W = {
    "MORNING": dict(RES=0.5, HUB=2.0, UNI=1.0, BIZ=0.5, MALL=3.0, PARK=4.0, NIGHT=0.3),
    "DAY": dict(RES=1.0, HUB=2.0, UNI=1.5, BIZ=1.0, MALL=3.0, PARK=3.0, NIGHT=0.4),
    "EVENING": dict(RES=3.0, HUB=1.5, UNI=0.5, BIZ=0.5, MALL=2.0, PARK=2.5, NIGHT=2.0),
    "NIGHT": dict(RES=2.0, HUB=1.5, UNI=0.5, BIZ=0.5, MALL=1.0, PARK=1.0, NIGHT=3.0),
}
DEMAND = {"weekday": (ORIGIN_W, DEST_W), "weekend": (WEEKEND_ORIGIN_W, WEEKEND_DEST_W)}

LEVELS = {
    "easy": dict(n_scooters=150, n_vans=2, n_zones=10, imbalance=0.5, cols=7, rows=5),
    "medium": dict(n_scooters=175, n_vans=3, n_zones=14, imbalance=0.8, cols=8, rows=6),
    "hard": dict(n_scooters=200, n_vans=5, n_zones=18, imbalance=1.0, cols=9, rows=7),
}

GA_PARAMS = dict(pop=80, gens=150, sa_iters=2500, elite=4, tour=3, p_cx=0.9, p_mut=0.35)
REPLAN_PARAMS = dict(pop=50, gens=60, sa_iters=800, elite=3, tour=3, p_cx=0.9, p_mut=0.35)


def ekey(u: int, v: int) -> tuple[int, int]:
    """Ключ неориентированного ребра (дорога двусторонняя, блокируется в обе стороны)."""
    return (u, v) if u < v else (v, u)


@dataclass
class Edge:
    length: float
    base_time: float
    central: float


class City:
    def __init__(self, rng: random.Random, cols: int, rows: int, spacing: float = 0.9):
        self.n = cols * rows
        self.coords: dict[int, tuple[float, float]] = {}
        jitter = 0.25 * spacing
        for r in range(rows):
            for c in range(cols):
                nid = r * cols + c
                self.coords[nid] = (
                    c * spacing + rng.uniform(-jitter, jitter),
                    r * spacing + rng.uniform(-jitter, jitter),
                )
        edges = set()
        for r in range(rows):
            for c in range(cols):
                nid = r * cols + c
                if c + 1 < cols:
                    edges.add(ekey(nid, nid + 1))
                if r + 1 < rows:
                    edges.add(ekey(nid, nid + cols))
        grid_edges = list(edges)
        rng.shuffle(grid_edges)
        for e in grid_edges:
            if rng.random() < 0.15:
                trial = edges - {e}
                if self._connected_edges(trial):
                    edges = trial
        for _ in range(max(3, self.n // 8)):
            r, c = rng.randrange(rows - 1), rng.randrange(cols - 1)
            edges.add(ekey(r * cols + c, (r + 1) * cols + c + 1))
        xs = [p[0] for p in self.coords.values()]
        ys = [p[1] for p in self.coords.values()]
        cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
        sigma = 0.35 * max(max(xs) - min(xs), max(ys) - min(ys))
        self.center = (cx, cy)
        self.adj: dict[int, dict[int, Edge]] = {i: {} for i in range(self.n)}
        for u, v in edges:
            (x1, y1), (x2, y2) = self.coords[u], self.coords[v]
            length = math.hypot(x1 - x2, y1 - y2) * rng.uniform(1.0, 1.2)
            speed = rng.uniform(0.38, V_MAX)
            d = math.hypot((x1 + x2) / 2 - cx, (y1 + y2) / 2 - cy)
            e = Edge(length, length / speed, math.exp(-0.5 * (d / sigma) ** 2))
            self.adj[u][v] = e
            self.adj[v][u] = e
        self.blocked = set()

    def _connected_edges(self, edges) -> bool:
        adj = {i: [] for i in range(self.n)}
        for u, v in edges:
            adj[u].append(v)
            adj[v].append(u)
        return self._bfs_count(adj) == self.n

    @staticmethod
    def _bfs_count(adj) -> int:
        seen, stack = {0}, [0]
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
        return len(seen)

    def connected_without(self, extra: tuple[int, int]) -> bool:
        """Останется ли граф связным, если дополнительно заблокировать ребро extra."""
        blk = self.blocked | {extra}
        adj = {u: [v for v in nb if ekey(u, v) not in blk] for u, nb in self.adj.items()}
        return self._bfs_count(adj) == self.n

    def block(self, u: int, v: int):
        self.blocked.add(ekey(u, v))

    def edge_time_len(self, u: int, v: int, slot: str) -> tuple[float, float]:
        e = self.adj[u][v]
        if ekey(u, v) in self.blocked:
            return INF, e.length
        return e.base_time * (1 + CONGESTION[slot] * e.central), e.length

    def neighbors(self, u: int, slot: str):
        for v, e in self.adj[u].items():
            if ekey(u, v) in self.blocked:
                continue
            yield v, e.base_time * (1 + CONGESTION[slot] * e.central), e.length


class Router:
    """A* для заданного слота дня. Кэш сбрасывается, когда меняется граф (блокировка)."""

    def __init__(self, city: City, slot: str):
        self.city, self.slot = city, slot
        self.cache: dict[tuple[int, int], tuple[float, float, list[int]]] = {}

    def invalidate(self):
        self.cache.clear()

    def query(self, s: int, g: int) -> tuple[float, float, list[int]]:
        """Возвращает (время_мин, длина_км, путь[узлы])."""
        key = (s, g)
        if key not in self.cache:
            self.cache[key] = self._astar(s, g)
        return self.cache[key]

    def _astar(self, start: int, goal: int):
        if start == goal:
            return 0.0, 0.0, [start]
        coords = self.city.coords
        gx, gy = coords[goal]

        def h(n):
            x, y = coords[n]
            return math.hypot(x - gx, y - gy) / V_MAX

        counter = itertools.count()
        open_heap = [(h(start), next(counter), start)]
        g = {start: 0.0}
        dlen = {start: 0.0}
        parent: dict[int, int] = {}
        closed = set()
        while open_heap:
            _, _, u = heapq.heappop(open_heap)
            if u in closed:
                continue
            if u == goal:
                path = [u]
                while path[-1] != start:
                    path.append(parent[path[-1]])
                path.reverse()
                return g[u], dlen[u], path
            closed.add(u)
            for v, tt, ll in self.city.neighbors(u, self.slot):
                if v in closed:
                    continue
                ng = g[u] + tt
                if ng < g.get(v, INF):
                    g[v] = ng
                    dlen[v] = dlen[u] + ll
                    parent[v] = u
                    heapq.heappush(open_heap, (ng + h(v), next(counter), v))
        return INF, INF, []


@dataclass
class Zone:
    zid: int
    node: int
    kind: str
    size: float


@dataclass
class Van:
    vid: int
    start_node: int


@dataclass
class Scenario:
    level: str
    city: City
    zones: list[Zone]
    current: list[int]
    target: list[int]
    vans: list[Van]
    work_slot: str
    next_slot: str
    window: int


def apportion(weights: list[float], total: int) -> list[int]:
    """Метод наибольших остатков: целые числа, сумма ровно total."""
    s = sum(weights)
    raw = [w / s * total for w in weights]
    base = [int(x) for x in raw]
    order = sorted(range(len(raw)), key=lambda i: raw[i] - base[i], reverse=True)
    for i in order[: total - sum(base)]:
        base[i] += 1
    return base


def make_scenario(
    level: str, transition_idx: int, seed: int, day_type: str = "weekday"
) -> Scenario:
    if day_type not in DEMAND:
        raise ValueError(f"Unknown day type: {day_type}")
    cfg = LEVELS[level]
    rng = random.Random(seed if day_type == "weekday" else f"{seed}:{day_type}")
    city = City(rng, cfg["cols"], cfg["rows"])

    kinds_cycle = [
        "RES",
        "BIZ",
        "HUB",
        "RES",
        "MALL",
        "UNI",
        "RES",
        "NIGHT",
        "PARK",
        "BIZ",
        "RES",
        "MALL",
        "HUB",
        "RES",
        "PARK",
        "NIGHT",
        "RES",
        "UNI",
    ]
    pref = {
        "BIZ": (0, 0.3),
        "MALL": (0, 0.45),
        "NIGHT": (0, 0.5),
        "HUB": (0.2, 0.7),
        "UNI": (0.3, 0.8),
        "PARK": (0.5, 1),
        "RES": (0.6, 1),
    }
    cx, cy = city.center
    by_center = sorted(
        range(city.n), key=lambda i: math.hypot(city.coords[i][0] - cx, city.coords[i][1] - cy)
    )
    used, zones = set(), []
    for zid, kind in enumerate(kinds_cycle[: cfg["n_zones"]]):
        lo, hi = pref[kind]
        pool = [n for n in by_center[int(lo * city.n) : max(int(hi * city.n), 1)] if n not in used]
        if not pool:
            pool = [n for n in range(city.n) if n not in used]
        node = rng.choice(pool)
        used.add(node)
        zones.append(Zone(zid, node, kind, rng.uniform(0.7, 1.3)))

    cur_slot, nxt_slot = TRANSITIONS[transition_idx]
    origin, destination = DEMAND[day_type]
    w_target = [origin[nxt_slot][z.kind] * z.size for z in zones]
    w_dest = [destination[cur_slot][z.kind] * z.size for z in zones]
    nt, nd = sum(w_target), sum(w_dest)
    lvl = cfg["imbalance"]
    w_cur = [
        ((1 - lvl) * a / nt + lvl * b / nd) * rng.uniform(0.85, 1.15)
        for a, b in zip(w_target, w_dest, strict=False)
    ]
    target = apportion(w_target, cfg["n_scooters"])
    current = apportion(w_cur, cfg["n_scooters"])

    start_nodes = rng.sample(range(city.n), cfg["n_vans"])
    vans = [Van(i, n) for i, n in enumerate(start_nodes)]
    return Scenario(
        level,
        city,
        zones,
        current,
        target,
        vans,
        cur_slot,
        nxt_slot,
        WINDOW_MIN[(cur_slot, nxt_slot)],
    )


@dataclass
class Task:
    tid: int
    src_zone: int
    dst_zone: int
    src_node: int
    dst_node: int
    qty: int
    charge: int = 0


def build_tasks(scn: Scenario, router: Router) -> dict[int, Task]:
    delta = [c - t for c, t in zip(scn.current, scn.target, strict=False)]
    supply = {z: d for z, d in enumerate(delta) if d > 0}
    demand = {z: -d for z, d in enumerate(delta) if d < 0}
    pairs = sorted(
        (router.query(scn.zones[s].node, scn.zones[d].node)[0], s, d)
        for s in supply
        for d in demand
    )
    tasks: dict[int, Task] = {}
    tid = 0
    for _, s, d in pairs:
        q = min(supply[s], demand[d])
        supply[s] -= q
        demand[d] -= q
        while q > 0:
            c = min(CAPACITY, q)
            tasks[tid] = Task(tid, s, d, scn.zones[s].node, scn.zones[d].node, c)
            tid += 1
            q -= c
    if any(supply.values()) or any(demand.values()):
        raise ValueError("Unbalanced supply and demand")
    return tasks


@dataclass
class VanState:
    vid: int
    node: int
    time: float
    carrying: int | None


def pmx(p1: list[int], p2: list[int], rng: random.Random) -> tuple[list[int], list[int]]:
    """Partially-Mapped Crossover (Week 10).
    1) выбираем два сечения [a, b); 2) сегмент родителя A копируется в потомка как есть;
    3) гены сегмента родителя B, которых нет в потомке, ставим на позицию, определённую
       цепочкой отображения (mapping) pa[i] -> позиция в pb; 4) остальные гены берём из B.
    Результат всегда корректная перестановка (без дубликатов)."""
    n = len(p1)
    if n < 3:
        return p1[:], p2[:]
    a, b = sorted(rng.sample(range(n + 1), 2))

    def child(pa, pb):
        c = [None] * n
        c[a:b] = pa[a:b]
        seg = set(pa[a:b])
        pos_in_pb = {g: i for i, g in enumerate(pb)}
        for i in range(a, b):
            g = pb[i]
            if g in seg:
                continue
            pos = i
            while a <= pos < b:
                pos = pos_in_pb[pa[pos]]
            c[pos] = g
        for i in range(n):
            if c[i] is None:
                c[i] = pb[i]
        return c

    return child(p1, p2), child(p2, p1)


def mutate(g: list[int], rng: random.Random) -> list[int]:
    """Swap (50%) / insertion (30%) / inversion (20%) - мутации для перестановок."""
    g = g[:]
    n = len(g)
    if n < 2:
        return g
    r = rng.random()
    i, j = rng.sample(range(n), 2)
    if r < 0.5:
        g[i], g[j] = g[j], g[i]
    elif r < 0.8:
        g.insert(j, g.pop(i))
    else:
        i, j = sorted((i, j))
        g[i : j + 1] = reversed(g[i : j + 1])
    return g


class Optimizer:
    def __init__(
        self,
        router: Router,
        tasks: dict[int, Task],
        rng: random.Random,
        service_time: float = SERVICE_PER_SCOOTER,
    ):
        self.router, self.tasks, self.rng = router, tasks, rng
        self.service_time = service_time

    def q(self, a: int, b: int):
        return self.router.query(a, b)

    def start_after_carry(self, vs: VanState) -> tuple[int, float, float]:
        """Если фургон уже везёт самокаты - сначала он обязан их выгрузить."""
        if vs.carrying is None:
            return vs.node, vs.time, 0.0
        t = self.tasks[vs.carrying]
        tt, dd, _ = self.q(vs.node, t.dst_node)
        return t.dst_node, vs.time + tt + t.qty * self.service_time, dd

    def evaluate(
        self, routes: list[list[int]], states: list[VanState]
    ) -> tuple[float, float, float]:
        makespan, total_dist = 0.0, 0.0
        for vs, route in zip(states, routes, strict=False):
            node, t, d = self.start_after_carry(vs)
            for tid in route:
                task = self.tasks[tid]
                t1, d1, _ = self.q(node, task.src_node)
                t2, d2, _ = self.q(task.src_node, task.dst_node)
                t += t1 + t2 + 2 * task.qty * self.service_time
                d += d1 + d2
                node = task.dst_node
            makespan = max(makespan, t)
            total_dist += d
        if makespan == INF:
            return INF, INF, INF
        return W_MAKESPAN * makespan + W_DIST * total_dist, makespan, total_dist

    def greedy_routes(self, pending: list[int], states: list[VanState]) -> list[list[int]]:
        routes = [[] for _ in states]
        pos, clock = [], []
        for s in states:
            n, t, _ = self.start_after_carry(s)
            pos.append(n)
            clock.append(t)
        order = sorted(
            pending, key=lambda i: -self.q(self.tasks[i].src_node, self.tasks[i].dst_node)[0]
        )
        for tid in order:
            task = self.tasks[tid]
            best, best_fin = 0, INF
            for k in range(len(states)):
                fin = (
                    clock[k]
                    + self.q(pos[k], task.src_node)[0]
                    + self.q(task.src_node, task.dst_node)[0]
                    + 2 * task.qty * self.service_time
                )
                if fin < best_fin:
                    best, best_fin = k, fin
            routes[best].append(tid)
            clock[best], pos[best] = best_fin, task.dst_node
        return routes

    def optimize(
        self,
        pending: list[int],
        states: list[VanState],
        seed_routes: list[list[int]] | None,
        params: dict,
    ):
        rng = self.rng
        V, m = len(states), len(pending)
        if m == 0:
            return [[] for _ in states], dict(f_greedy=0, f_ga=0, f_final=0, evals=0)
        idx = {tid: i for i, tid in enumerate(pending)}
        L = m + V - 1

        def decode(g):
            routes = [[]]
            for gene in g:
                if gene < m:
                    routes[-1].append(pending[gene])
                else:
                    routes.append([])
            return routes

        def encode(routes):
            g = []
            for i, r in enumerate(routes):
                g += [idx[t] for t in r]
                if i < V - 1:
                    g.append(m + i)
            return g

        cache: dict[tuple, float] = {}

        def fit(g):
            k = tuple(g)
            if k not in cache:
                cache[k] = self.evaluate(decode(g), states)[0]
            return cache[k]

        population = [encode(self.greedy_routes(pending, states))]
        f_greedy = fit(population[0])
        if seed_routes is not None and sorted(t for r in seed_routes for t in r) == sorted(pending):
            population.append(encode(seed_routes))
        while len(population) < params["pop"]:
            g = list(range(L))
            rng.shuffle(g)
            population.append(g)

        for _ in range(params["gens"]):
            population.sort(key=fit)
            nxt = [p[:] for p in population[: params["elite"]]]
            while len(nxt) < params["pop"]:
                p1 = min(rng.sample(population, params["tour"]), key=fit)
                p2 = min(rng.sample(population, params["tour"]), key=fit)
                if rng.random() < params["p_cx"]:
                    c1, c2 = pmx(p1, p2, rng)
                else:
                    c1, c2 = p1[:], p2[:]
                for c in (c1, c2):
                    if rng.random() < params["p_mut"]:
                        c = mutate(c, rng)
                    nxt.append(c)
            population = nxt[: params["pop"]]
        population.sort(key=fit)
        best, f_best = population[0], fit(population[0])
        f_ga = f_best

        cur, f_cur = best[:], f_best
        T0 = max(1.0, 0.03 * f_best)
        T_end = 0.01
        iters = params["sa_iters"]
        alpha = (T_end / T0) ** (1.0 / max(iters, 1))
        T = T0
        for _ in range(iters):
            cand = mutate(cur, rng)
            f_c = fit(cand)
            delta = f_c - f_cur
            if delta < 0 or rng.random() < math.exp(-delta / T):
                cur, f_cur = cand, f_c
                if f_cur < f_best:
                    best, f_best = cur[:], f_cur
            T *= alpha
        return decode(best), dict(f_greedy=f_greedy, f_ga=f_ga, f_final=f_best, evals=len(cache))


@dataclass
class Step:
    t: float
    node: int
    action: str | None = None
    tid: int | None = None
    leg_dist: float = 0.0


def build_trace(
    vs: VanState, route: list[int], router: Router, tasks: dict[int, Task]
) -> list[Step]:
    """Разворачивает маршрут фургона в пошаговый "трек" по узлам графа со временем прибытия."""
    city, slot = router.city, router.slot
    steps = [Step(vs.time, vs.node)]
    node, t = vs.node, vs.time

    def go(target):
        nonlocal node, t
        tt, _, path = router.query(node, target)
        if tt == INF:
            raise RuntimeError("граф стал несвязным")
        for u, v in zip(path, path[1:], strict=False):
            et, el = city.edge_time_len(u, v, slot)
            t += et
            steps.append(Step(t, v, None, None, el))
        node = target

    def serve(action, tid):
        nonlocal t
        t += tasks[tid].qty * SERVICE_PER_SCOOTER
        steps.append(Step(t, node, action, tid))

    if vs.carrying is not None:
        go(tasks[vs.carrying].dst_node)
        serve("drop", vs.carrying)
    for tid in route:
        go(tasks[tid].src_node)
        serve("pickup", tid)
        go(tasks[tid].dst_node)
        serve("drop", tid)
    return steps


def pick_edge(remaining: list[list[Step]], city: City, rng: random.Random):
    """Выбирает ребро для блокировки среди рёбер, по которым фургоны ЕЩЁ поедут
    (и граф остаётся связным) - имитация ДТП/ремонта на маршруте."""
    usage: dict[tuple[int, int], int] = {}
    for rem in remaining:
        for a, b in zip(rem, rem[1:], strict=False):
            if a.node != b.node:
                k = ekey(a.node, b.node)
                usage[k] = usage.get(k, 0) + 1
    cands = [
        (c, k) for k, c in usage.items() if k not in city.blocked and city.connected_without(k)
    ]
    if not cands:
        return None
    top = max(c for c, _ in cands)
    return rng.choice([k for c, k in cands if c == top])


def run_scenario(scn: Scenario, block_fracs: list[float], seed: int, verbose: bool = True) -> dict:
    rng = random.Random(seed + 1000)
    city = scn.city
    city.blocked = set()
    router = Router(city, scn.work_slot)
    tasks = build_tasks(scn, router)
    opt = Optimizer(router, tasks, rng)
    states = [VanState(v.vid, v.start_node, 0.0, None) for v in scn.vans]
    status = {tid: "pending" for tid in tasks}
    counts = list(scn.current)
    logs: dict[int, list[Step]] = {s.vid: [Step(0.0, s.node)] for s in states}

    t0 = time.perf_counter()
    routes, info = opt.optimize(list(tasks), states, None, GA_PARAMS)
    plan_ms = (time.perf_counter() - t0) * 1000
    initial_routes = [r[:] for r in routes]
    traces = [build_trace(s, r, router, tasks) for s, r in zip(states, routes, strict=False)]
    planned_makespan = max(tr[-1].t for tr in traces)
    planned_dist = sum(st.leg_dist for tr in traces for st in tr)

    events = sorted(block_fracs)
    replans = []

    def apply(step: Step, vs: VanState):
        task = tasks[step.tid]
        if step.action == "pickup":
            status[step.tid] = "carried"
            vs.carrying = step.tid
            counts[task.src_zone] -= task.qty
            if not 0 <= task.qty <= CAPACITY or counts[task.src_zone] < 0:
                raise ValueError("Invalid pickup quantity or insufficient stock")
        else:
            status[step.tid] = "done"
            vs.carrying = None
            counts[task.dst_zone] += task.qty

    def advance(vs: VanState, tr: list[Step], t_ev: float) -> list[Step]:
        """Продвигает фургон до момента t_ev. Фургон, находящийся на ребре, доезжает до его конца
        (нельзя телепортироваться): "точка фиксации" - первый шаг со временем > t_ev."""
        j = next((i for i, s in enumerate(tr) if s.t > t_ev), len(tr) - 1)
        for st in tr[1 : j + 1]:
            logs[vs.vid].append(st)
            if st.action:
                apply(st, vs)
        vs.node, vs.time = tr[j].node, tr[j].t
        return tr[j:]

    for frac in events:
        t_ev = frac * planned_makespan
        remaining = [advance(s, tr, t_ev) for s, tr in zip(states, traces, strict=False)]
        routes = [[t for t in r if status[t] == "pending"] for r in routes]
        edge = pick_edge(remaining, city, rng)
        if edge is None:
            continue
        city.block(*edge)
        router.invalidate()
        hit = any(
            ekey(a.node, b.node) == edge
            for rem in remaining
            for a, b in zip(rem, rem[1:], strict=False)
            if a.node != b.node
        )
        rec = dict(time=round(t_ev, 2), edge=edge, affects_plan=hit)
        if hit:
            old_fit = opt.evaluate(routes, states)[0]
            pending = [tid for tid, s in status.items() if s == "pending"]
            t1 = time.perf_counter()
            routes, info2 = opt.optimize(pending, states, routes, REPLAN_PARAMS)
            rec.update(
                replan_ms=round((time.perf_counter() - t1) * 1000, 1),
                fitness_old_plan=round(old_fit, 1),
                fitness_new_plan=round(info2["f_final"], 1),
            )
        replans.append(rec)
        traces = [build_trace(s, r, router, tasks) for s, r in zip(states, routes, strict=False)]

    for s, tr in zip(states, traces, strict=False):
        advance(s, tr, INF)

    if not all(v == "done" for v in status.values()):
        raise RuntimeError("не все задачи выполнены")
    if counts != scn.target:
        raise RuntimeError("дисбаланс не устранён")

    finish = {vid: lg[-1].t for vid, lg in logs.items()}
    dist = {vid: sum(s.leg_dist for s in lg) for vid, lg in logs.items()}
    return dict(
        tasks=tasks,
        logs=logs,
        finish=finish,
        dist=dist,
        makespan=max(finish.values()),
        total_distance=sum(dist.values()),
        planned_makespan=planned_makespan,
        planned_distance=planned_dist,
        plan_ms=plan_ms,
        ga_info=info,
        replans=replans,
        initial_routes=initial_routes,
        final_counts=counts,
    )


def run_day(level: str, seed: int, day_type: str = "weekday") -> list[dict]:
    """Run four consecutive transitions, carrying final stock into the next one."""
    counts, day = None, []
    for idx, (current, following) in enumerate(TRANSITIONS):
        scn = make_scenario(level, idx, seed, day_type)
        if counts is not None:
            scn.current = list(counts)
        res = run_scenario(scn, [], seed, verbose=False)
        counts = res["final_counts"]
        day.append(
            {
                "transition": f"{current}->{following}",
                "target": list(scn.target),
                "final_counts": list(counts),
                "makespan": res["makespan"],
            }
        )
    return day


def zname(scn: Scenario, z: int) -> str:
    return f"Z{z}({scn.zones[z].kind})"


def print_report(scn: Scenario, res: dict):
    tasks = res["tasks"]
    print("=" * 100)
    print(
        f"УРОВЕНЬ {scn.level.upper()}: {sum(scn.current)} самокатов, {len(scn.zones)} зон, "
        f"{len(scn.vans)} фургонов, переход {scn.work_slot} -> {scn.next_slot}"
    )
    print(
        f"Узлов в графе: {scn.city.n}, рёбер: {sum(len(a) for a in scn.city.adj.values()) // 2}, "
        f"задач перевозки: {len(tasks)}"
    )
    print("-" * 100)
    print("Дисбаланс по зонам (сейчас -> нужно):")
    for z, zone in enumerate(scn.zones):
        d = scn.current[z] - scn.target[z]
        print(
            f"  {zname(scn, z):10s} узел {zone.node:3d}: "
            f"{scn.current[z]:3d} -> {scn.target[z]:3d}  "
            f"({'+' if d > 0 else ''}{d})"
        )
    print("-" * 100)
    print("1) ПЛАН РАСПРЕДЕЛЕНИЯ (какой фургон какие зоны посещает, сколько забирает/выгружает):")
    for vid, route in enumerate(res["initial_routes"]):
        items = [
            f"{zname(scn, tasks[t].src_zone)} забрать {tasks[t].qty} -> "
            f"{zname(scn, tasks[t].dst_zone)}"
            for t in route
        ]
        print(f"  Фургон {vid}: " + ("; ".join(items) if items else "(без задач)"))
    print("-" * 100)
    print("2) МАРШРУТНЫЕ ЛИСТЫ (фактическое выполнение, с учётом перепланирования):")
    node2zone = {z.node: z.zid for z in scn.zones}
    for vid, lg in res["logs"].items():
        print(f"  Фургон {vid}: старт в узле {lg[0].node}")
        prev_t, seg, seg_d = 0.0, [lg[0].node], 0.0
        for st in lg[1:]:
            if st.action is None:
                seg.append(st.node)
                seg_d += st.leg_dist
                arrive = st.t
            else:
                task = tasks[st.tid]
                verb = "забрать" if st.action == "pickup" else "выгрузить"
                zone = scn.zones[node2zone[st.node]]
                print(
                    f"    t={st.t:7.1f} мин | {verb:9s} {task.qty:2d} шт. в {zname(scn, zone.zid)} "
                    f"| путь {'→'.join(map(str, seg))} | перегон "
                    f"{arrive - prev_t if len(seg) > 1 else 0:5.1f} мин, {seg_d:5.2f} км"
                )
                prev_t, seg, seg_d = st.t, [st.node], 0.0
                arrive = st.t
    print("-" * 100)
    if res["replans"]:
        print("3) СОБЫТИЯ БЛОКИРОВКИ ДОРОГ И ПЕРЕПЛАНИРОВАНИЕ:")
        for r in res["replans"]:
            extra = ""
            if r["affects_plan"]:
                extra = (
                    f" -> ПЕРЕПЛАНИРОВАНО за {r['replan_ms']} мс "
                    f"(фитнес старого плана {r['fitness_old_plan']} -> "
                    f"нового {r['fitness_new_plan']})"
                )
            else:
                extra = " -> маршруты не затронуты, перепланирование не нужно"
            print(f"  t={r['time']} мин: закрыто ребро {r['edge']}{extra}")
        print("-" * 100)
    print("ИТОГОВЫЕ МЕТРИКИ:")
    print(
        f"  Метрика 1 - время выполнения всех задач (max по фургонам): {res['makespan']:.1f} мин "
        f"(окно {scn.window} мин: "
        f"{'ВЫПОЛНЕНО' if res['makespan'] <= scn.window else 'НЕ УСПЕВАЕМ'})"
    )
    print(f"  Метрика 2 - суммарный пробег всех фургонов: {res['total_distance']:.2f} км")
    print(
        f"  Плановые значения до блокировок: {res['planned_makespan']:.1f} мин, "
        f"{res['planned_distance']:.2f} км"
    )
    print(
        "  По фургонам (мин / км): "
        + ", ".join(f"#{v}: {res['finish'][v]:.1f}/{res['dist'][v]:.1f}" for v in res["finish"])
    )
    gi = res["ga_info"]
    print(
        f"  Оптимизатор: жадный {gi['f_greedy']:.1f} -> GA(PMX) {gi['f_ga']:.1f} -> "
        f"+SA {gi['f_final']:.1f} "
        f"(фитнес = {W_MAKESPAN}*makespan + {W_DIST}*км), время {res['plan_ms']:.0f} мс"
    )
    print(f"  Проверка: все дисбалансы устранены = {res['final_counts'] == scn.target}")


def main():
    ap = argparse.ArgumentParser(description="Smart rebalancing and routing of shared scooters")
    ap.add_argument("--level", default="all", choices=["all"] + list(LEVELS))
    ap.add_argument(
        "--transition",
        type=int,
        default=3,
        choices=range(4),
        help="0: MORNING->DAY, 1: DAY->EVENING, 2: EVENING->NIGHT, 3: NIGHT->MORNING (по умолч.)",
    )
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument(
        "--day-type",
        default="weekday",
        choices=["weekday", "weekend"],
        help="профиль спроса: будни или выходные",
    )
    ap.add_argument(
        "--day", action="store_true", help="прогнать все четыре перехода, перенося остатки"
    )
    ap.add_argument("--case", help="benchmark scenario JSON")
    ap.add_argument(
        "--blocks", type=int, default=1, help="сколько дорог блокируем во время выполнения"
    )
    ap.add_argument("--out", default="results.json")
    ap.add_argument("--quiet", action="store_true", help="не печатать маршрутные листы")
    args = ap.parse_args()
    if args.blocks < 0:
        ap.error("--blocks must be non-negative")
    if args.case:
        from benchmark_adapter import solve

        try:
            with open(args.case, encoding="utf-8") as source:
                case = json.load(source)
            solution = solve(case, args.seed)
            with open(args.out, "w", encoding="utf-8") as target:
                json.dump(solution, target, indent=2)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            ap.exit(1, f"Error: {exc}\n")
        return

    levels = list(LEVELS) if args.level == "all" else [args.level]
    if args.day:
        report = {lv: run_day(lv, args.seed, args.day_type) for lv in levels}
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        for lv, day in report.items():
            print(f"{lv}: " + ", ".join(entry["transition"] for entry in day))
        print(f"Суточный план сохранён в {args.out}")
        return
    fracs = [(i + 1) / (args.blocks + 1) * 0.8 for i in range(args.blocks)]
    summary = []
    for lv in levels:
        scn = make_scenario(lv, args.transition, args.seed, args.day_type)
        res = run_scenario(scn, fracs, args.seed)
        if not args.quiet:
            print_report(scn, res)
        summary.append(
            dict(
                level=lv,
                vans=len(scn.vans),
                zones=len(scn.zones),
                tasks=len(res["tasks"]),
                makespan_min=round(res["makespan"], 2),
                total_distance_km=round(res["total_distance"], 2),
                planned_makespan_min=round(res["planned_makespan"], 2),
                replans=res["replans"],
                plan_ms=round(res["plan_ms"]),
            )
        )
    print("\n" + "=" * 100 + "\nСВОДКА ПО БЕНЧМАРКАМ")
    print(
        f"{'level':8s}{'vans':>5s}{'zones':>6s}{'tasks':>6s}{'makespan,min':>14s}{'distance,km':>13s}{'replans':>8s}"
    )
    for s in summary:
        print(
            f"{s['level']:8s}{s['vans']:5d}{s['zones']:6d}{s['tasks']:6d}{s['makespan_min']:14.1f}"
            f"{s['total_distance_km']:13.2f}{sum(r['affects_plan'] for r in s['replans']):8d}"
        )
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=list)
    print(f"\nСводка сохранена в {args.out}")


if __name__ == "__main__":
    main()
