
"""分位监视取样流构造（按种子生成；验收侧另有未公开的形态）。

一条取样是 (取值, 权重)：取值是 0..4095 的整数（上游按固定刻度表量化），
权重是 1..1024 的整数。分辨率参数由上游给出，取值集合为 16/64/256/1024/4096。
"""
import random

KEYS = 4096
MAXW = 1024
RESOLUTIONS = (16, 64, 256, 1024, 4096)
PUBLIC = ("uniform", "bimodal", "tail", "same", "wide", "heavy", "tiny",
          "single", "bulk", "mid", "big", "empty")


def items(case="uniform", seed=7, n=None):
    """返回 (取样列表, 不同取值个数)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return [], 0
    if case == "single":
        return [(2048, 7)], 1
    if case == "same":
        return [(1234, 1 + i % 9) for i in range(500)], 1
    if case == "tiny":
        return [(2, 5), (2, 3), (3, 1024), (4095, 1), (0, 1)], 4
    if case == "wide":
        return [(k, 1 + (k * 7) % MAXW) for k in range(KEYS)], KEYS
    if case == "heavy":
        out = []
        for i in range(600):
            out.append((i % 7, 1 if i % 3 else MAXW))
        return out, 7
    if case == "bimodal":
        out = []
        for i in range(3000):
            k = 300 + (i % 40) if i % 2 else 3600 + (i % 40)
            out.append((k, 1 + i % 4))
        return out, 80
    if case == "tail":
        out = []
        for i in range(2500):
            k = min(KEYS - 1, int(rnd.expovariate(0.002)))
            out.append((k, 1))
        return out, len(set(k for k, _w in out))
    if case == "uniform":
        size = n or 4000
        out = []
        for i in range(size):
            out.append((i % 97, 1))
        return out, min(97, size)
    if case == "bulk":
        size = n or 16384
        out = []
        for i in range(size):
            out.append(((i * 37) % KEYS, 1 + (i % MAXW)))
        return out, min(KEYS, size)
    if case == "mid":
        size = n or 131072
        out = []
        for i in range(size):
            out.append(((i * 131) % KEYS, 1 + (i % 8)))
        return out, min(KEYS, size)
    if case == "big":
        size = n or 1048576
        out = []
        for i in range(size):
            out.append(((i * 13) % KEYS, 1 + (i % 4)))
        return out, min(KEYS, size)
    raise ValueError(case)


def gen(n=1048576, seed=5):
    """同分布的一次性流（大档位用，避免一次铺满内存）。"""
    rnd = random.Random(seed)
    i = 0
    while i < n:
        yield ((i * 13 + rnd.randint(0, 5)) % KEYS, 1 + (i % 4))
        i += 1


def batches(rows, mode="whole", seed=7, k=8):
    """把取样列表按不同粒度注入（whole / single / random / shuffle）。"""
    n = len(rows)
    if mode == "whole":
        return [list(rows)]
    if mode == "single":
        return [[r] for r in rows] or [[]]
    if mode == "random":
        rnd = random.Random(seed)
        cuts = sorted(rnd.sample(range(1, n), min(k, max(n - 1, 0)))) if n > 1 else []
        out = []
        prev = 0
        for c in cuts:
            out.append(list(rows[prev:c]))
            prev = c
        out.append(list(rows[prev:]))
        return out
    if mode == "shuffle":
        rnd = random.Random(seed)
        out = list(rows)
        rnd.shuffle(out)
        return [out]
    raise ValueError(mode)
