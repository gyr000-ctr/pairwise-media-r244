
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import gc
import math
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


def _tokens(stmt):
    """第二条参照用的独立切词器（与只读参照的切法不同）。"""
    toks = []
    i = 0
    L = len(stmt)
    while i < L:
        c = stmt[i]
        if c in b" \t\r\n\f\v":
            i += 1
            continue
        if 48 <= c <= 57 or c == 46:
            j = i
            while j < L:
                d = stmt[j]
                if 48 <= d <= 57 or d == 46 or d in (101, 69):
                    j += 1
                elif d in (43, 45) and j > i and stmt[j - 1] in (101, 69):
                    j += 1
                else:
                    break
            text = stmt[i:j]
            try:
                v = float(text)
            except ValueError:
                raise ValueError(40004)
            if v != v or math.isinf(v):
                raise ValueError(40007)
            toks.append((0, v))
            i = j
            continue
        if c in b"+-*/()":
            toks.append((1, c))
            i += 1
            continue
        raise ValueError(40003)
    return toks


class _RD(object):
    """递归下降 + 精确有理数求值（与只读参照算法不同）。"""

    def __init__(self, toks):
        self.t = toks
        self.i = 0
        self.depth = 0
        self.maxd = 0
        self.c = [0, 0, 0, 0]
        self.cu = 0
        self.exact = False

    def val(self, x):
        if self.exact:
            return Fraction(x)
        return x

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def expr(self):
        v = self.term()
        while True:
            t = self.peek()
            if t is None or t[0] != 1 or t[1] not in (43, 45):
                return v
            self.i += 1
            r = self.term()
            if t[1] == 43:
                self.c[0] += 1
                v = v + r
            else:
                self.c[1] += 1
                v = v - r

    def term(self):
        v = self.unary()
        while True:
            t = self.peek()
            if t is None or t[0] != 1 or t[1] not in (42, 47):
                return v
            self.i += 1
            r = self.unary()
            if t[1] == 42:
                self.c[2] += 1
                v = v * r
            else:
                self.c[3] += 1
                if r == 0:
                    raise ValueError(40006)
                v = v / r

    def unary(self):
        t = self.peek()
        if t is not None and t[0] == 1 and t[1] in (43, 45):
            self.i += 1
            if t[1] == 45:
                self.cu += 1
                return -self.unary()
            return self.unary()
        return self.prim()

    def prim(self):
        t = self.peek()
        if t is None:
            raise ValueError(40005)
        if t[0] == 0:
            self.i += 1
            return self.val(t[1])
        if t[1] != 40:
            raise ValueError(40005)
        self.i += 1
        self.depth += 1
        if self.depth > 64:
            raise ValueError(40002)
        if self.depth > self.maxd:
            self.maxd = self.depth
        v = self.expr()
        self.depth -= 1
        t = self.peek()
        if t is None:
            raise ValueError(40001)
        if t[0] != 1 or t[1] != 41:
            raise ValueError(40005)
        self.i += 1
        return v


def _stmt_value(stmt, exact):
    toks = _tokens(stmt)
    if not toks:
        return None
    p = _RD(toks)
    p.exact = exact
    v = p.expr()
    if p.i != len(toks):
        raise ValueError(40005)
    return (v, p.maxd, p.c[0], p.c[1], p.c[2], p.c[3], p.cu)


def exact(blob):
    """第二条参照：整块切句，逐句精确有理数求值后再整体一次求和。"""
    n = 0
    skipped = 0
    sc = [0, 0, 0, 0, 0]
    maxd = 0
    c = [0, 0, 0, 0]
    cu = 0
    total = Fraction(0)
    atot = Fraction(0)
    dead = False
    for stmt in blob.split(b";")[:-1]:
        try:
            r = _stmt_value(stmt, True)
        except ValueError as e:
            code = e.args[0] if e.args else 0
            if code < 40003:
                raise
            skipped += 1
            sc[code - 40003] += 1
            continue
        if r is None:
            continue
        n += 1
        if r[1] > maxd:
            maxd = r[1]
        c[0] += r[2]
        c[1] += r[3]
        c[2] += r[4]
        c[3] += r[5]
        cu += r[6]
        total += r[0]
        atot += abs(r[0])
    return {"stmts": n, "skipped": skipped, "skip_codes": sc, "max_depth": maxd,
            "ops": c, "unary": cu, "value_sum": float(total), "abs_sum": float(atot)}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("stmts", "skipped", "max_depth", "unary"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    if list(got.get("skip_codes") or []) != list(exp["skip_codes"]):
        fail("%s skip_codes=%r 期望 %r" % (tag, got.get("skip_codes"), exp["skip_codes"]))
    if list(got.get("ops") or []) != list(exp["ops"]):
        fail("%s ops=%r 期望 %r" % (tag, got.get("ops"), exp["ops"]))
    for k in ("value_sum", "abs_sum"):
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

    got = core.parse(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.parse(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、功能：六类语句形态 × 四种切分粒度（整块 / 逐字节 / 结构边界 / 随机千组）
    for case in ("ints", "floats", "unary", "nested", "shapes", "mixed"):
        raw, _n = cases.stream(case, 7)
        exp = exact(raw)
        ref = witness.parse([raw])
        for mode, k in (("whole", 0), ("byte", 0), ("edge", 0),
                        ("random", 2), ("random", 7), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k, k=k)
            got = core.parse(parts)
            verify(got, exp, "%s/%s%d" % (case, mode, k))
            verify(got, ref, "%s/%s%d" % (case, mode, k))

    # 二、任意切分等价：短流枚举全部两个切点（切点落在分号、括号、运算符与数字中间）
    raw, _n = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for i in range(n + 1):
        for j in range(i, n + 1):
            verify(core.parse([raw[:i], raw[i:j], raw[j:]]), exp, "切点(%d,%d)" % (i, j))

    # 三、精度：1e150 尺度混排、近零抵消、次正规
    for case in ("scale", "cancel", "subnormal"):
        raw, _n = cases.stream(case, 9)
        for mode in ("whole", "byte", "edge"):
            both(raw, cases.split(raw, mode), case + "/" + mode)

    # 四、边界与畸形：逐类唯一编号，跳过型继续 / 致命型终止，之后仍可继续
    good = cases.stream("mixed", 5)[0]
    fatal = [
        (40001, b"1+(2*3;"),
        (40001, b"1+2)*3;"),
        (40002, b"(" * 65 + b"1" + b")" * 65 + b";"),
    ]
    skip = [
        (40003, b"1+#2;"),
        (40003, b"1+2\x00;"),
        (40004, b"1e+;"),
        (40004, b".;"),
        (40005, b"1 2;"),
        (40005, b"2*;"),
        (40005, b"1+" + b"2" * 4200 + b";"),
        (40006, b"1/0;"),
        (40007, b"1e200*1e200;"),
    ]
    for code, chunk in fatal:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.parse(parts)
                fail("致命畸形流 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("致命畸形流错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("致命畸形流抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    for code, chunk in skip:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            got = core.parse(parts)
            if got["stmts"] != 0 or got["skipped"] != 1:
                fail("跳过型畸形 %d 的计数不对: %r" % (code, got))
            if got["skip_codes"][code - 40003] != 1:
                fail("跳过型畸形 %d 的编号落错: %r" % (code, got["skip_codes"]))
    # 跳过型畸形之后同一入口仍可用，且按编号累计
    ok = core.parse([b"1/0;2+3;"])
    if ok["stmts"] != 1 or ok["skipped"] != 1 or ok["value_sum"] != 5.0:
        fail("跳过型畸形之后的结果不对: %r" % (ok,))
    if ok["skip_codes"] != [0, 0, 0, 1, 0]:
        fail("跳过型编号累计不对: %r" % (ok["skip_codes"],))
    for cut in (0, 1, 2, 5, 11, len(good) - 1, len(good)):
        verify(core.parse([good[:cut]]), exact(good[:cut]), "截断%d" % cut)

    # 五、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与暂存峰值
    unit = b"123456789+987654321*2-12345678;"
    for name, count in (("4KB", 120), ("1MB", 32000), ("4MB", 128000)):
        blob = unit * count
        core.reset_stats()
        got, peak = peak_of(lambda: core.parse([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("staging", 0) > MEM_MAX:
            fail("%s 暂存峰值 %d 字节超过 %d" % (name, st["staging"], MEM_MAX))
        if st.get("bytes", 0) != len(blob):
            fail("%s 已消费字节 %r != %d" % (name, st.get("bytes"), len(blob)))
        if st.get("stmts", 0) != got["stmts"]:
            fail("%s 语句计数与自报不一致" % name)
        del blob, got

    # 六、性能：与只读参照比吞吐，且规模放大 10 倍后每字节耗时涨幅不超过 10%
    raw, _n = cases.stream("bulk", 12)
    parts = cases.split(raw, "whole")
    core.parse(parts)
    tb, tn = best_pair(lambda: witness.parse(parts), lambda: core.parse(parts), reps=5)
    verify(core.parse(parts), witness.parse(parts), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    blob = cases.stream("big", 22)[0]
    small = cases.head(blob, 2048)
    big = cases.head(blob, 20480)
    del blob
    gc.collect()
    for _ in range(3):
        core.parse([small])
        core.parse([big])
    t_small, t_big = per_unit_pair(lambda: core.parse([small]),
                                   lambda: core.parse([big]), len(small), len(big), reps=11)
    if t_big > (1.0 + DROP) * t_small:
        fail("规模放大 10 倍后每字节耗时从 %.2f ns 涨到 %.2f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 七、稳定性：8 线程并发结果与单线程一致
    docs = []
    for case in ("ints", "floats", "unary", "mixed"):
        raw, _n = cases.stream(case, 41)
        docs.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                verify(core.parse(cases.split(raw, "edge")), exp, "并发%d" % k)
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
        verify(core.parse([raw]), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK streamrec")
    sys.exit(0)


if __name__ == "__main__":
    main()
