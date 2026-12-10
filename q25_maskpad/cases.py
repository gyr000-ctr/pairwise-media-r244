
"""补齐批流构造（按种子生成；验收侧另有未公开的形态）。

一帧的布局：版本字节 v（1/2/4 字节取值宽度），随后 v 的宽度减一个必须为零的
填充字节，然后是 u16 小端的有效长度、u16 小端的桶长度（1..512）、
ceil(桶长度/8) 字节的掩码（低位在前，1 表示该位置有效，超出桶长的位必须为零），
再是桶长度个逐元素取值。桶里被掩掉的位置可以是任意字节（包括非有限值）。
v=1 是 1 字节有符号定点，取值等于整数除以 128；v=2 是 2 字节半精度；v=3 是
4 字节单精度。帧与帧首尾相接，不留分隔。
"""
import random
import struct

WIDTH = {1: 1, 2: 2, 3: 4}
MAXBUCKET = 512
PUBLIC = ("dense", "sparse", "half", "alt", "none", "tail", "scale",
          "subnormal", "cancel", "garbage", "tiny", "bulk", "mid", "big", "empty")


def _int8(values):
    out = []
    for x in values:
        if x != x:
            out.append(0)
        elif x > 0.9:
            out.append(127)
        elif x < -0.9:
            out.append(-127)
        else:
            out.append(int(round(x * 128.0)))
    return out


def _fp16(values):
    out = []
    for x in values:
        if x != x:
            out.append(float("nan"))
        elif x > 65504.0:
            out.append(65504.0)
        elif x < -65504.0:
            out.append(-65504.0)
        else:
            out.append(x)
    return out


def _enc(ver, values):
    w = WIDTH[ver]
    if ver == 1:
        return struct.pack("<%db" % len(values), *_int8(values))
    if ver == 2:
        return struct.pack("<%de" % len(values), *_fp16(values))
    return struct.pack("<%df" % len(values), *values)


def frame(ver, values, keep=None, garbage=None):
    """整帧字节：keep 为每个位置是否有效，garbage 垫在被掩掉的位置上。"""
    w = WIDTH[ver]
    bucket = len(values)
    if keep is None:
        keep = [True] * bucket
    valid = 0
    mask = bytearray((bucket + 7) // 8)
    for i in range(bucket):
        if keep[i]:
            mask[i >> 3] |= 1 << (i & 7)
            valid += 1
    if garbage is None:
        garbage = [0.0]
    payload = []
    for i in range(bucket):
        payload.append(values[i] if keep[i] else garbage[i % len(garbage)])
    return (bytes([ver]) + b"\x00" * (w - 1)
            + struct.pack("<HH", valid, bucket) + bytes(mask) + _enc(ver, payload))


def _keep_pattern(kind, bucket, rnd):
    if kind == "dense":
        return [True] * bucket
    if kind == "none":
        return [False] * bucket
    if kind == "sparse":
        return [(i % 4) == 0 for i in range(bucket)]
    if kind == "half":
        return [(i % 2) == 0 for i in range(bucket)]
    if kind == "alt":
        return [(i * 3) % 5 in (0, 1) for i in range(bucket)]
    if kind == "tail":
        return [i >= bucket - 3 or i % 7 == 0 for i in range(bucket)]
    return [rnd.random() < 0.6 for _ in range(bucket)]


def _frames(case, seed):
    rnd = random.Random(seed)
    if case == "empty":
        return []
    if case == "tiny":
        return [(3, [1.0, 2.0, 3.0], [True, False, True], None)]
    if case == "dense":
        return [(3, [rnd.uniform(-4.0, 4.0) for _ in range(64)], None, None)
                for _ in range(12)]
    if case == "sparse":
        return [(2, [rnd.uniform(-4.0, 4.0) for _ in range(96)],
                 _keep_pattern("sparse", 96, rnd), None) for _ in range(12)]
    if case == "half":
        return [(1, [rnd.uniform(-1.0, 1.0) for _ in range(128)],
                 _keep_pattern("half", 128, rnd), None) for _ in range(10)]
    if case == "alt":
        return [(3, [rnd.uniform(-2.0, 2.0) for _ in range(77)],
                 _keep_pattern("alt", 77, rnd), None) for _ in range(10)]
    if case == "none":
        return [(3, [rnd.uniform(-2.0, 2.0) for _ in range(48)],
                 _keep_pattern("none", 48, rnd), [float("nan")]) for _ in range(6)]
    if case == "tail":
        return [(2, [rnd.uniform(-3.0, 3.0) for _ in range(101)],
                 _keep_pattern("tail", 101, rnd), None) for _ in range(10)]
    if case == "scale":
        out = []
        for i in range(9):
            ver = (3, 2, 1)[i % 3]
            lim = 1e20 if ver == 3 else (6e4 if ver == 2 else 1.0)
            out.append((ver, [rnd.uniform(-lim, lim) for _ in range(40)],
                        _keep_pattern("alt", 40, rnd), None))
        return out
    if case == "subnormal":
        return [(2, [6e-8, 1.2e-7, 3e-8, -6e-8],
                 [True, False, True, True], None),
                (3, [1e-40, 2e-40, 3e-40, 4e-40], [True, True, False, True], None)]
    if case == "cancel":
        return [(3, [1e16, 1.0, -1e16, 3.0, 1e20, -1e20, 7.0, 0.5],
                 [True, True, True, True, True, True, True, True], None),
                (3, [1e16, 1.0, -1e16, -3.0], [True, False, True, True], None)]
    if case == "garbage":
        nan = float("nan")
        inf = float("inf")
        out = []
        for i in range(8):
            keep = _keep_pattern("half", 64, rnd)
            out.append(((1, 2, 3)[i % 3], [rnd.uniform(-3.0, 3.0) for _ in range(64)],
                        keep, [nan, inf, -inf, 1e38]))
        return out
    if case == "bulk":
        out = []
        for i in range(32):
            bucket = 512
            kind = "dense" if i < 24 else "half"
            out.append(((1, 2, 3)[i % 3],
                        [rnd.uniform(-9.0, 9.0) for _ in range(bucket)],
                        _keep_pattern(kind, bucket, rnd), None))
        return out
    if case == "mid":
        return [(3, [rnd.uniform(-9.0, 9.0) for _ in range(512)],
                 _keep_pattern("dense", 512, rnd), None) for _ in range(512)]
    if case == "big":
        return [(3, [rnd.uniform(-9.0, 9.0) for _ in range(512)],
                 _keep_pattern("dense", 512, rnd), None) for _ in range(2048)]
    raise ValueError(case)


def stream(case="dense", seed=7):
    """返回 (字节串, 有效取值总个数)。"""
    fr = _frames(case, seed)
    if not fr:
        return b"", 0
    parts = []
    nvalid = 0
    for ver, values, keep, garbage in fr:
        parts.append(frame(ver, values, keep, garbage))
        if keep is None:
            nvalid += len(values)
        else:
            nvalid += sum(1 for x in keep if x)
    return b"".join(parts), nvalid


def edges(data):
    """帧头、填充、长度字段、掩码与取值中间的切点位置。"""
    out = []
    i = 0
    L = len(data)
    while i < L:
        v = data[i]
        if v not in (1, 2, 3):
            break
        w = WIDTH[v]
        if i + w + 4 > L:
            break
        bucket = data[i + w + 2] | (data[i + w + 3] << 8)
        if bucket == 0 or bucket > MAXBUCKET:
            break
        masklen = (bucket + 7) // 8
        total = w + 4 + masklen + bucket * w
        for d in (1, w, w + 1, w + 2, w + 3, w + 4, w + 4 + masklen // 2,
                  w + 4 + masklen + 1):
            p = i + d
            if p < L:
                out.append(p)
        mid = i + w + 4 + masklen + (bucket // 2) * w + (w // 2)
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
        bucket = data[i + w + 2] | (data[i + w + 3] << 8)
        if bucket == 0 or bucket > MAXBUCKET:
            break
        i += w + 4 + (bucket + 7) // 8 + bucket * w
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
