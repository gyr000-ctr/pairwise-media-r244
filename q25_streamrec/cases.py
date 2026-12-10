
"""语句流构造（按种子生成；验收侧另有未公开的形态）。

流由若干语句拼成，语句之间以分号分隔；一条语句是一个算术表达式，
允许整数/小数/指数字面量、一元正负号、四则运算与圆括号。
"""
import random

PUBLIC = ("ints", "floats", "unary", "nested", "shapes", "mixed",
          "scale", "cancel", "subnormal", "tiny", "bulk", "big", "empty")


def _chain(rnd, terms, lo=-40, hi=40):
    out = [str(rnd.randint(lo, hi))]
    for _ in range(terms - 1):
        out.append(rnd.choice("+-*"))
        out.append(str(rnd.randint(lo, hi)))
    return "".join(out)


def _statements(case, seed):
    rnd = random.Random(seed)
    if case == "empty":
        return []
    if case == "ints":
        return [_chain(rnd, 6) for _ in range(48)]
    if case == "floats":
        out = []
        for _ in range(40):
            a = round(rnd.uniform(-9.0, 9.0), 4)
            b = round(rnd.uniform(-9.0, 9.0), 4)
            e = rnd.choice((-6, -3, 0, 3, 6))
            out.append("%r*(%re%d)+%r" % (a, b, e, round(rnd.uniform(-3.0, 3.0), 3)))
        return out
    if case == "unary":
        return ["--3+4", "2*-3", "-(1+2)*3", "-5", "+7", "2--3", "-(2-(3-4))",
                "-(-(-2))", "3*-(-4)", "-1e3*2", "-(6/3)+8", "5+--6"]
    if case == "nested":
        out = []
        for k in range(24):
            depth = 2 + k % 19
            s = "1+2"
            for _ in range(depth):
                s = "(" + s + "*2)"
            out.append(s)
        return out
    if case == "shapes":
        return ["", "   ", "7", "0/1", "  \t\r\n  ", "1+2-3+4-5", "((((((1))))))",
                "2*3*4*5*6", "100/8/5", "0.5+0.25+0.125"]
    if case == "mixed":
        out = []
        for i in range(36):
            pick = i % 5
            if pick == 0:
                out.append(_chain(rnd, 4))
            elif pick == 1:
                out.append("(%r+%r)*%r" % (round(rnd.uniform(-5, 5), 3),
                                           round(rnd.uniform(-5, 5), 3),
                                           rnd.choice((-2, -1, 1, 2, 4))))
            elif pick == 2:
                out.append("-(%d-%d)/%d" % (rnd.randint(1, 99), rnd.randint(1, 99),
                                            rnd.choice((2, 4, 8, 16))))
            elif pick == 3:
                out.append("((%d+%d)*(%d-%d))" % (rnd.randint(1, 50), rnd.randint(1, 50),
                                                  rnd.randint(1, 50), rnd.randint(1, 50)))
            else:
                out.append("  %d * ( %d + %d )  " % (rnd.randint(-9, 9),
                                                     rnd.randint(-9, 9),
                                                     rnd.randint(-9, 9)))
        return out
    if case == "scale":
        return ["1e150*3-1e150*2+1.5", "1e150*2-1e150+7", "-(1e150-1e150)+4e149",
                "1e-150*3+1e-150*5", "1e150/1e140*2"]
    if case == "cancel":
        return ["(1e15+1-1e15+2)", "(3-1e15+1e15-1)", "((1e15+5)-(1e15+2))",
                "(1e15-1e15)+7", "(2*1e15-2*1e15+9)"]
    if case == "subnormal":
        return ["5e-324*3", "5e-324*2-5e-324", "5e-324+5e-324+5e-324",
                "1e-322*2-1e-322", "5e-324*0+5e-324"]
    if case == "tiny":
        return ["1+2*3", "-(4)", "(5-6)*7", "8"]
    if case == "bulk":
        out = []
        for _ in range(160):
            parts = [str(rnd.randint(10 ** 8, 10 ** 10))]
            for _ in range(12):
                parts.append(rnd.choice("+-*"))
                parts.append(str(rnd.randint(10 ** 8, 10 ** 10)))
            out.append("".join(parts))
        return out
    if case == "big":
        out = []
        for _ in range(8192):
            out.append(_chain(rnd, 5, -9, 9))
        return out
    raise ValueError(case)


def stream(case="mixed", seed=7):
    """返回 (字节串, 语句条数)。"""
    stmts = _statements(case, seed)
    if not stmts:
        return b"", 0
    data = (";".join(stmts) + ";").encode("ascii")
    return data, len(stmts)


def load(case="bulk", seed=7):
    """返回与 stream 相同分布、但按段产出的字节块（大档位用）。"""
    data, _n = stream(case, seed)
    return data


def head(data, limit):
    """取不超过 limit 字节、且以语句分号收尾的前缀（规模档用）。"""
    cut = data.rfind(b";", 0, limit)
    if cut < 0:
        return data[:limit]
    return data[:cut + 1]


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / edge / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "edge":
        out = []
        prev = 0
        for i in range(n):
            if data[i] in b";()+-*/":
                if i > prev:
                    out.append(data[prev:i])
                out.append(data[i:i + 1])
                prev = i + 1
        if prev < n:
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
