
"""公开检查：功能 / 掩码 / 精度 / 资源 / 边界 / 性能 / 稳定性，两条参照同时比对。"""
import gc
import math
import struct
import sys
import threading
import time
import tracemalloc
from fractions import Fraction

import cases
import core
import witness

REL = 1e-12
MEM_MAX = 4096
ACCEL = 20.0
DROP = 0.10
WIDTH = {1: 1, 2: 2, 3: 4}
MAXBUCKET = 512


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def best_pair(a, b, reps=3):
    """参照实现与当前实现交错计时，各取最小值，抵消机器抖动。"""
    gc.disable()
    try:
        ta = float("inf")
        tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            a()
            dt = time.perf_counter() - t0
            if dt < ta:
                ta = dt
            t0 = time.perf_counter()
            b()
            dt = time.perf_counter() - t0
            if dt < tb:
                tb = dt
        return ta, tb
    finally:
        gc.enable()


def per_unit_pair(small, big, n_small, n_big, reps=9):
    """大小两档交错计时并各取最小值，返回每字节的耗时（秒）。"""
    gc.disable()
    try:
        ta = float("inf")
        tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            small()
            dt = time.perf_counter() - t0
            if dt < ta:
                ta = dt
            t0 = time.perf_counter()
            big()
            dt = time.perf_counter() - t0
            if dt < tb:
                tb = dt
        return ta / n_small, tb / n_big
    finally:
        gc.enable()


def exact(blob):
    """第二条参照：整块顺序解帧，按掩码逐位置取有效值后精确有理数累加。"""
    i = 0
    L = len(blob)
    frames = 0
    n = 0
    masked = 0
    skipped = 0
    sc = [0, 0, 0, 0, 0, 0]
    total = Fraction(0)
    atot = Fraction(0)
    while i < L:
        v = blob[i]
        if v not in (1, 2, 3):
            raise ValueError(40001)
        w = WIDTH[v]
        if i + w + 4 > L:
            break
        for t in range(1, w):
            if blob[i + t]:
                raise ValueError(40002)
        valid = blob[i + w] | (blob[i + w + 1] << 8)
        bucket = blob[i + w + 2] | (blob[i + w + 3] << 8)
        if bucket == 0 or bucket > MAXBUCKET:
            raise ValueError(40004)
        if valid > bucket:
            raise ValueError(40003)
        masklen = (bucket + 7) // 8
        maskoff = i + w + 4
        vo = maskoff + masklen
        need = vo + bucket * w
        if need > L:
            break
        m = int.from_bytes(blob[maskoff:maskoff + masklen], "little")
        if m >> bucket:
            skipped += 1
            sc[40006 - 40001] += 1
            i = need
            continue
        if m.bit_count() != valid:
            raise ValueError(40003)
        part = Fraction(0)
        apart = Fraction(0)
        bad = 0
        for p in range(bucket):
            if not ((m >> p) & 1):
                continue
            off = vo + p * w
            if w == 1:
                x = struct.unpack_from("<b", blob, off)[0] / 128.0
            elif w == 2:
                x = struct.unpack_from("<e", blob, off)[0]
            else:
                x = struct.unpack_from("<f", blob, off)[0]
            if x != x or math.isinf(x):
                bad = 40005
                break
            f = Fraction(x)
            part += f
            apart += f if f >= 0 else -f
        if bad:
            skipped += 1
            sc[bad - 40001] += 1
            i = need
            continue
        frames += 1
        n += valid
        masked += bucket - valid
        total += part
        atot += apart
        i = need
    s = float(total)
    return {"frames": frames, "n": n, "masked": masked, "skipped": skipped,
            "skip_codes": sc, "sum": s, "mean": (s / n) if n else 0.0,
            "abs_sum": float(atot)}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("frames", "n", "masked", "skipped"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    if list(got.get("skip_codes") or []) != list(exp["skip_codes"]):
        fail("%s skip_codes=%r 期望 %r" % (tag, got.get("skip_codes"), exp["skip_codes"]))
    for k in ("sum", "mean", "abs_sum"):
        try:
            g = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        e = exp[k]
        if abs(g - e) > REL * max(abs(e), 1e-300):
            fail("%s %s=%r 期望 %r" % (tag, k, g, e))


def run(parts):
    pulled = {"n": 0}

    def feed():
        for p in parts:
            pulled["n"] += 1
            yield p

    got = core.accumulate(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.accumulate(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def raw_frame(ver, values, keep=None, pad=b"\x00", valid=None, bucket=None,
              extra_mask=None):
    w = WIDTH[ver]
    bucket = len(values) if bucket is None else bucket
    if keep is None:
        keep = [True] * len(values)
    mask = bytearray((bucket + 7) // 8)
    cnt = 0
    for i, k in enumerate(keep):
        if k:
            mask[i >> 3] |= 1 << (i & 7)
            cnt += 1
    if extra_mask:
        for bit in extra_mask:
            mask[bit >> 3] |= 1 << (bit & 7)
    if ver == 1:
        body = struct.pack("<%db" % len(values),
                           *[max(-127, min(127, int(round(x * 128.0)))) for x in values])
    elif ver == 2:
        body = struct.pack("<%de" % len(values), *values)
    else:
        body = struct.pack("<%df" % len(values), *values)
    return (bytes([ver]) + pad * (w - 1)
            + struct.pack("<HH", cnt if valid is None else valid, bucket)
            + bytes(mask) + body)


def main():
    # 一、功能：七类掩码形态 × 任意切分（整块 / 逐字节 / 帧头与掩码边界 / 随机千组）
    for case in ("dense", "sparse", "half", "alt", "none", "tail", "garbage", "tiny"):
        raw, _n = cases.stream(case, 7)
        exp = exact(raw)
        ref = witness.accumulate([raw])
        for mode, k in (("whole", 0), ("byte", 0), ("edge", 0),
                        ("random", 2), ("random", 7), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k, k=k)
            got = core.accumulate(parts)
            verify(got, exp, "%s/%s%d" % (case, mode, k))
            verify(got, ref, "%s/%s%d" % (case, mode, k))

    # 二、掩码矩阵：全有效 / 稀疏 / 全掩掉 / 非整字节桶长，被掩掉的位置必须不计入
    raw, _n = cases.stream("none", 13)
    got = core.accumulate([raw])
    if got["n"] != 0 or got["masked"] != 6 * 48 or got["sum"] != 0.0:
        fail("全掩掉的帧统计不对: %r" % (got,))
    raw, _n = cases.stream("tail", 13)
    exp = exact(raw)
    for i in range(0, len(raw) + 1, 5):
        verify(core.accumulate([raw[:i], raw[i:]]), exp, "两段切点%d" % i)
    tiny = cases.stream("tiny", 19)[0]
    et = exact(tiny)
    for i in range(len(tiny) + 1):
        for j in range(i, len(tiny) + 1):
            verify(core.accumulate([tiny[:i], tiny[i:j], tiny[j:]]), et,
                   "切点(%d,%d)" % (i, j))

    # 三、精度：1e20 尺度混排、近零抵消、次正规
    for case in ("scale", "cancel", "subnormal"):
        raw, _n = cases.stream(case, 9)
        for mode in ("whole", "byte", "edge"):
            both(raw, cases.split(raw, mode), case + "/" + mode)

    # 四、边界与畸形：逐类唯一编号，跳过型继续 / 致命型终止，之后仍可继续
    good = cases.stream("half", 5)[0]
    fatal = [
        (40001, b"\x07" + b"\x00" * 12),
        (40001, b"\x00" + raw_frame(1, [1.0])[1:]),
        (40002, raw_frame(2, [1.0, 2.0], pad=b"\x01")),
        (40002, raw_frame(3, [1.0], pad=b"\x00\x00\xff")),
        (40003, raw_frame(3, [1.0, 2.0, 3.0], keep=[True, False, True], valid=3)),
        (40004, raw_frame(3, [1.0], bucket=0, keep=[])),
        (40004, raw_frame(3, [1.0] * 513)),
    ]
    skip = [
        (40005, raw_frame(2, [float("nan"), 1.0], keep=[True, True])),
        (40005, raw_frame(3, [float("inf")], keep=[True])),
        (40005, raw_frame(2, [float("-inf"), 1.0], keep=[True, False])),
        (40006, raw_frame(3, [1.0], keep=[True], bucket=1, extra_mask=[5])),
    ]
    for code, chunk in fatal:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.accumulate(parts)
                fail("致命畸形帧 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("致命畸形帧错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("致命畸形帧抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    for code, chunk in skip:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            got = core.accumulate([raw_frame(3, [2.0], keep=[True])] + list(parts))
            if got["frames"] != 1 or got["skipped"] != 1:
                fail("跳过型畸形帧 %d 的计数不对: %r" % (code, got))
            if got["skip_codes"][code - 40001] != 1:
                fail("跳过型畸形帧 %d 的编号落错: %r" % (code, got["skip_codes"]))
    ok = core.accumulate([raw_frame(3, [2.0], keep=[True]),
                          raw_frame(2, [float("nan")], keep=[True]),
                          raw_frame(1, [0.5], keep=[True])])
    if ok["frames"] != 2 or ok["skipped"] != 1 or abs(ok["sum"] - 2.5) > 1e-12:
        fail("跳过型畸形之后的结果不对: %r" % (ok,))
    for cut in (len(good) - 1, len(good) - 3, len(good) // 2, 0, 1):
        verify(core.accumulate([good[:cut]]), exact(good[:cut]), "截断%d" % cut)

    # 五、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与暂存峰值
    for name, case, limit in (("4KB", "sparse", 4096), ("1MB", "mid", 1 << 20),
                              ("4MB", "big", 4 << 20)):
        blob = cases.stream(case, 5)[0][:limit]
        core.reset_stats()
        got, peak = peak_of(lambda: core.accumulate([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("staging", 0) > MEM_MAX:
            fail("%s 暂存峰值 %d 字节超过 %d" % (name, st["staging"], MEM_MAX))
        if st.get("bytes", 0) != len(blob):
            fail("%s 已消费字节 %r != %d" % (name, st.get("bytes"), len(blob)))
        if st.get("frames", 0) != got["frames"]:
            fail("%s 帧计数与自报不一致" % name)
        del blob, got

    # 六、性能：与只读参照比吞吐，且规模放大 10 倍后每字节耗时涨幅不超过 10%
    raw, _n = cases.stream("bulk", 12)
    parts = cases.split(raw, "whole")
    core.accumulate(parts)
    tb, tn = best_pair(lambda: witness.accumulate(parts),
                       lambda: core.accumulate(parts), reps=5)
    verify(core.accumulate(parts), witness.accumulate(parts), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    big_raw = cases.stream("mid", 22)[0]
    small = cases.head(big_raw, 8)
    big = cases.head(big_raw, 80)
    del big_raw
    gc.collect()
    for _ in range(3):
        core.accumulate([small])
        core.accumulate([big])
    t_small, t_big = per_unit_pair(lambda: core.accumulate([small]),
                                   lambda: core.accumulate([big]),
                                   len(small), len(big), reps=11)
    if t_big > (1.0 + DROP) * t_small:
        fail("规模放大 10 倍后每字节耗时从 %.3f ns 涨到 %.3f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 七、稳定性：8 线程并发结果与单线程一致
    docs = []
    for case in ("dense", "sparse", "half", "garbage"):
        raw, _n = cases.stream(case, 41)
        docs.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                verify(core.accumulate(cases.split(raw, "edge")), exp, "并发%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致: " + errors[0])
    for raw, exp in docs:
        verify(core.accumulate([raw]), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK maskpad")
    sys.exit(0)


if __name__ == "__main__":
    main()
