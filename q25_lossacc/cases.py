
"""损失帧流构造（按种子生成；验收侧另有未公开的形态）。

一帧的布局：版本字节 v（1/2/4 字节取值宽度），随后 v 的宽度减一个必须为零的
填充字节，然后是 u16 小端元素个数（1..512），再是逐元素取值。
v=1 是 1 字节有符号定点，取值等于整数除以 128；v=2 是 2 字节半精度；v=3 是
4 字节单精度。帧与帧首尾相接，不留分隔。
"""
import random
import struct

WIDTH = {1: 1, 2: 2, 3: 4}
MAXCNT = 512
PUBLIC = ("mix", "half", "single", "int8", "zero", "one", "subnormal",
          "scale", "cancel", "tiny", "bulk", "mid", "big", "empty")


def frame(ver, values):
    w = WIDTH[ver]
    if ver == 1:
        body = struct.pack("<%db" % len(values),
                           *[max(-127, min(127, int(round(x * 128.0)))) for x in values])
    elif ver == 2:
        body = struct.pack("<%de" % len(values), *values)
    else:
        body = struct.pack("<%df" % len(values), *values)
    return bytes([ver]) + b"\x00" * (w - 1) + struct.pack("<H", len(values)) + body


def _rnd_vals(rnd, n, lo=-4.0, hi=4.0):
    return [rnd.uniform(lo, hi) for _ in range(n)]


def _frames(case, seed):
    rnd = random.Random(seed)
    if case == "empty":
        return []
    if case == "mix":
        out = []
        for i in range(48):
            ver = (1, 2, 3, 2)[i % 4]
            out.append((ver, _rnd_vals(rnd, 1 + (i * 7) % 33)))
        return out
    if case == "half":
        return [(2, _rnd_vals(rnd, 64)) for _ in range(20)]
    if case == "single":
        return [(3, _rnd_vals(rnd, 64)) for _ in range(20)]
    if case == "int8":
        return [(1, _rnd_vals(rnd, 128)) for _ in range(20)]
    if case == "zero":
        return [(1, [0.0] * 128), (2, [0.0] * 64), (3, [0.0] * 512)]
    if case == "one":
        return [(3, [1.5])]
    if case == "subnormal":
        return [(2, [6e-8, 1.2e-7, 3e-8]), (3, [1e-40, 2e-40, 3e-40]),
                (2, [-6e-8, 1.2e-7, -3e-8])]
    if case == "scale":
        out = []
        for i in range(12):
            ver = (3, 2, 1)[i % 3]
            lim = 1e20 if ver == 3 else (6e4 if ver == 2 else 1.0)
            out.append((ver, _rnd_vals(rnd, 32, -lim, lim)))
        return out
    if case == "cancel":
        return [(3, [1e16, 1.0, -1e16, 3.0]), (3, [-3.0, 1e16, -1e16, 2.0]),
                (1, [1.0, -1.0, 0.0078125]), (3, [1e20, -1e20, 7.0])]
    if case == "tiny":
        return [(1, [1.0]), (2, [0.5, -0.25]), (3, [1.0, 2.0, 3.0])]
    if case == "bulk":
        out = []
        for i in range(32):
            out.append(((1, 2, 3)[i % 3], _rnd_vals(rnd, 512, -9.0, 9.0)))
        return out
    if case == "mid":
        return [(3, _rnd_vals(rnd, 512, -9.0, 9.0)) for _ in range(512)]
    if case == "big":
        return [(3, _rnd_vals(rnd, 512, -9.0, 9.0)) for _ in range(2048)]
    raise ValueError(case)


def stream(case="mix", seed=7):
    """返回 (字节串, 取值总个数)。"""
    fr = _frames(case, seed)
    if not fr:
        return b"", 0
    parts = [frame(v, vals) for v, vals in fr]
    return b"".join(parts), sum(len(vals) for _v, vals in fr)


def edges(data):
    """帧头、填充、计数与取值中间的切点位置。"""
    out = []
    i = 0
    L = len(data)
    while i < L:
        v = data[i]
        if v not in (1, 2, 3):
            break
        w = WIDTH[v]
        if i + w + 1 >= L:
            break
        cnt = data[i + w] | (data[i + w + 1] << 8)
        if cnt == 0 or cnt > MAXCNT:
            break
        total = w + 2 + cnt * w
        for d in (1, w, w + 1, w + 2):
            p = i + d
            if p < L:
                out.append(p)
        mid = i + w + 2 + (cnt // 2) * w + (w // 2)
        if i < mid < L:
            out.append(mid)
        i += total
    return out


def head(data, nframes):
    """取前 nframes 整帧（规模档用，保证切在帧边界上）。"""
    i = 0
    for _ in range(nframes):
        if i >= len(data):
            break
        v = data[i]
        if v not in (1, 2, 3):
            break
        w = WIDTH[v]
        cnt = data[i + w] | (data[i + w + 1] << 8)
        i += w + 2 + cnt * w
    return data[:i]


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / edge / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "edge":
        cuts = sorted(set(edges(data)))
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out or [b""]
    if mode == "random":
        rnd = random.Random(seed)
        cuts = sorted(rnd.sample(range(1, n), min(k, max(n - 1, 0)))) if n > 1 else []
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out
    raise ValueError(mode)
