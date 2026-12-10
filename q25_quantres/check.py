
"""公开检查：不变量 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import gc
import math
import random
import sys
import threading
import time
import tracemalloc
from fractions import Fraction

import cases
import core
import witness

KEYS = 4096
MAXW = 1024
REL = 1e-12
MEM_MAX = 4096
ACCEL = 20.0
DROP = 0.10
RES = (16, 64, 256, 1024, 4096)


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
    """大小两档交错计时并各取最小值，返回每条的耗时（秒）。"""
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


def exact(rows):
    """第二条参照：按取值建表后按键升序精确累计（与只读参照算法不同）。"""
    tab = {}
    n = 0
    for k, wt in rows:
        if type(k) is not int or k < 0 or k >= KEYS:
            continue
        if type(wt) is not int or wt < 1 or wt > MAXW:
            continue
        tab[k] = tab.get(k, 0) + wt
        n += 1
    if not tab:
        return {"n": 0, "w_total": 0, "skipped": 0, "skip_codes": [0, 0, 0],
                "p50": -1, "p90": -1, "p99": -1, "mean": 0.0, "top": -1}
    ks = sorted(tab)
    wsum = sum(tab[k] for k in ks)
    sx = sum(k * tab[k] for k in ks)
    r50 = (50 * wsum + 99) // 100
    r90 = (90 * wsum + 99) // 100
    r99 = (99 * wsum + 99) // 100
    p = [-1, -1, -1]
    cum = 0
    top = ks[0]
    tw = -1
    for k in ks:
        cum += tab[k]
        if p[0] < 0 and cum >= r50:
            p[0] = k
        if p[1] < 0 and cum >= r90:
            p[1] = k
        if p[2] < 0 and cum >= r99:
            p[2] = k
        if tab[k] > tw:
            tw = tab[k]
            top = k
    return {"n": n, "w_total": wsum, "skipped": 0, "skip_codes": [0, 0, 0],
            "p50": p[0], "p90": p[1], "p99": p[2],
            "mean": float(Fraction(sx, wsum)), "top": top}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("n", "w_total", "skipped", "p50", "p90", "p99", "top"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    if list(got.get("skip_codes") or []) != list(exp["skip_codes"]):
        fail("%s skip_codes=%r 期望 %r" % (tag, got.get("skip_codes"), exp["skip_codes"]))
    try:
        g = float(got.get("mean"))
    except (TypeError, ValueError):
        fail("%s mean 不是数值" % tag)
    e = exp["mean"]
    if abs(g - e) > REL * max(abs(e), 1e-300):
        fail("%s mean=%r 期望 %r" % (tag, g, e))


def feed(batches):
    def gen():
        for b in batches:
            for r in b:
                yield r
    return gen()


def run(batches, res):
    pulled = {"n": 0}

    def gen():
        for b in batches:
            for r in b:
                pulled["n"] += 1
                yield r

    got = core.quantiles(gen(), res)
    total = sum(len(b) for b in batches)
    if pulled["n"] > total:
        fail("取样被重复消费")
    return got


def both(rows, batches, tag, res=256):
    exp = exact(rows)
    verify(run(batches, res), exp, tag + "/逐键重算")
    verify(run(batches, res), witness.quantiles(feed(batches), res), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、不变量：六个形态 × 五个分辨率档，结果与分辨率无关且与两条参照逐项一致
    for case in ("uniform", "bimodal", "tail", "same", "wide", "heavy", "tiny",
                 "single"):
        rows, _k = cases.items(case, 7)
        exp = exact(rows)
        base = None
        for res in RES:
            got = core.quantiles(iter(rows), res)
            verify(got, exp, "%s/res%d" % (case, res))
            verify(got, witness.quantiles(iter(rows), res), "%s/res%d" % (case, res))
            if base is None:
                base = got
            elif got != base:
                fail("%s 在分辨率 %d 下的结果与 %r 不同" % (case, res, base))

    # 二、注入粒度：整块 / 逐条 / 随机 8 段 / 洗牌，结果逐项相同
    rows, _k = cases.items("tail", 9)
    exp = exact(rows)
    for mode, k in (("whole", 0), ("single", 0), ("random", 2), ("random", 8),
                    ("shuffle", 3)):
        got = core.quantiles(feed(cases.batches(rows, mode, seed=k, k=k)), 1024)
        verify(got, exp, "注入/%s%d" % (mode, k))

    # 三、精度：权重悬殊、全同取值、满刻度表
    for case in ("heavy", "same", "wide"):
        rows, _k = cases.items(case, 13)
        both(rows, [rows], case)

    # 四、边界与畸形：逐类唯一编号，跳过型继续 / 致命型终止，之后仍可继续
    good, _k = cases.items("uniform", 5)
    fatal = [
        (40001, 0),
        (40001, 100),
        (40001, 4095),
        (40002, "huge"),
    ]
    for code, res in fatal:
        if res == "huge":
            huge = ((i % KEYS, 1) for i in range(1048577))
            try:
                core.quantiles(huge, 256)
                fail("致命畸形 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("致命畸形错误码 %r 期望 %d" % (e.args[:1], code))
            continue
        try:
            core.quantiles(iter(good), res)
            fail("致命畸形 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("致命畸形错误码 %r 期望 %d" % (e.args[:1], code))
    skip = [
        (40003, (-1, 1)),
        (40003, (KEYS, 1)),
        (40003, (1.5, 1)),
        (40004, (0, 0)),
        (40004, (0, MAXW + 1)),
        (40004, (0, 2.5)),
        (40005, (1, 2, 3)),
        (40005, 7),
    ]
    for code, rec in skip:
        got = core.quantiles(iter([(100, 3), rec, (100, 2)]), 64)
        if got["n"] != 2 or got["skipped"] != 1:
            fail("跳过型畸形 %d 的计数不对: %r" % (code, got))
        if got["skip_codes"][code - 40003] != 1:
            fail("跳过型畸形 %d 的编号落错: %r" % (code, got["skip_codes"]))
        if got["w_total"] != 5 or got["p50"] != 100:
            fail("跳过型畸形 %d 之后的结果不对: %r" % (code, got))
    verify(core.quantiles(iter(good), 16), exact(good), "坏输入之后复算")

    # 五、资源：约 4 KB / 1 MB / 4 MB 三档，新增内存峰值与统计表复用
    core.reset_stats()
    for name, n in (("4KB", 512), ("1MB", 131072), ("4MB", 1048576)):
        _r, peak = peak_of(lambda: core.quantiles(cases.gen(n), 256))
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
    st = core.stats()
    if st.get("alloc", 0) != 0:
        fail("统计表被新增分配了 %d 次（跨调用不复用）" % st["alloc"])

    # 六、性能：与只读参照比吞吐，且规模放大 10 倍后每条耗时涨幅不超过 10%
    bulk, _k = cases.items("bulk", 12)
    core.quantiles(iter(bulk), 256)
    tb, tn = best_pair(lambda: witness.quantiles(iter(bulk), 256),
                       lambda: core.quantiles(iter(bulk), 256), reps=5)
    verify(core.quantiles(iter(bulk), 256), witness.quantiles(iter(bulk), 256), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    small = cases.items("uniform", 21, 8192)[0]
    big = cases.items("uniform", 22, 81920)[0]
    gc.collect()
    for _ in range(3):
        core.quantiles(cases.gen(4096, 21), 256)
        core.quantiles(cases.gen(40960, 22), 256)
    t_small, t_big = per_unit_pair(lambda: core.quantiles(cases.gen(4096, 21), 256),
                                   lambda: core.quantiles(cases.gen(40960, 22), 256),
                                   4096, 40960, reps=11)
    if t_big > (1.0 + DROP) * t_small:
        fail("规模放大 10 倍后每条耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 七、稳定性：连续 50 轮不退化，8 线程并发与单线程一致
    stable, _k = cases.items("bimodal", 31)
    exp = exact(stable)
    _r, pk1 = peak_of(lambda: core.quantiles(iter(stable), 256))
    for _ in range(50):
        verify(core.quantiles(iter(stable), 256), exp, "重复轮次")
    _r, pk2 = peak_of(lambda: core.quantiles(iter(stable), 256))
    if pk2 > pk1 + 1024:
        fail("连续调用后峰值从 %d 涨到 %d 字节" % (pk1, pk2))

    docs = []
    for case in ("uniform", "bimodal", "tail", "wide"):
        rows, _k = cases.items(case, 41)
        docs.append((rows, exact(rows)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                rows, exp = docs[(k + r) % len(docs)]
                verify(core.quantiles(iter(rows), RES[k % len(RES)]), exp, "并发%d" % k)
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
    for rows, exp in docs:
        verify(core.quantiles(iter(rows), 256), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK quantres")
    sys.exit(0)


if __name__ == "__main__":
    main()
