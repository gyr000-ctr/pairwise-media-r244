"""流式表达式语句解析组件。

设计要点
--------
* ``parse(chunks)`` 按字节顺序消费任意粒度的字节片段：用 C 层 ``find(';')``
  把分片流切成语句段，跨片只在可复用的线程本地暂存缓冲（``bytearray``）中
  保留“当前一条语句”的前缀；遇到 ``;`` 才完整解析并结清，流尾没有分号的
  残句静默丢弃。切分方式与注入顺序不影响结果。
* 每条语句由一个单遍“运算符栈 + 操作数栈”的优先级求值器处理，词法覆盖
  （40003）、数值字面量畸形/超长（40004）、括号匹配与嵌套峰值
  （40001/40002 致命）、语法错误（40005）、除零（40006）、非有限值
  （40007）在同一次线性扫描中判定。归约顺序与递归下降文法完全一致
  （左结合、一元递归绑定最近本原），因此 float 运算次序与计数逐项对齐
  只读参照。
* 跳过型错误整条语句丢弃、按编号累计后继续；致命错误抛 ``ValueError(code)``
  终止整条流。
* 总和用 Kahan 补偿求和，O(1) 额外状态、不保存语句值列表；操作数/运算符
  栈与暂存缓冲均按线程复用、跨语句 clear 后保留容量。
"""

import threading

__all__ = ("parse", "reset_stats", "stats")

#: 模块级自报计数器（check.py / bench.py 读取）。
_STATS = {"bytes": 0, "staging": 0, "stmts": 0}

#: 每个工作线程一个可复用暂存区；八线程并发时互不干扰。
_TLS = threading.local()

# 字节码点。
TAB = 9
LF = 10
VT = 11
FF = 12
CR = 13
SP = 32
DIGIT0 = 48
DIGIT1 = 57
DOT = 46
E_LOW = 101
E_UP = 69
PLUS = 43
MINUS = 45
STAR = 42
SLASH = 47
LPAREN = 40
RPAREN = 41
SEMI = 59
SEMI_B = b";"

WS = frozenset((TAB, LF, VT, FF, CR, SP))

_MAX_STMT = 4000          # 单条语句超过 4000 字节 -> 40005
_MAX_DEPTH = 64           # 嵌套深度 > 64 -> 40002
_MAX_LITERAL = 512        # 单个数值字面量超过 512 字节 -> 40004

_INF = float("inf")
_NINF = float("-inf")

# 运算符内部编码与优先级（一元负号优先级最高）。
ADD = 1
SUB = 2
MUL = 3
DIV = 4
LPAREN_OP = 5
UNEG = 6
_PREC = (0, 1, 1, 2, 2, 0, 3)


class _Skip(Exception):
    """跳过型畸形：携带唯一错误编号（40003..40007）。"""

    __slots__ = ("code",)

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _read_number(b, i, n):
    """扫描一个数值字面量并转成 float，返回 (结束下标, 值)。

    词法形态与只读参照的正则一致；畸形 float -> 40004，非有限 -> 40007，
    字面量长度超过 512 -> 40004。常见短纯整数直接累加后转 float。
    """
    start = i
    iv = 0
    ndig = 0
    pure_int = True
    c = b[i]
    if DIGIT0 <= c <= DIGIT1:
        while i < n:
            d = b[i]
            if not (DIGIT0 <= d <= DIGIT1):
                break
            iv = iv * 10 + (d - DIGIT0)
            ndig += 1
            i += 1
        if i < n and b[i] == DOT:
            pure_int = False
            i += 1
            while i < n and DIGIT0 <= b[i] <= DIGIT1:
                i += 1
    else:  # c == '.'
        pure_int = False
        i += 1
        while i < n and DIGIT0 <= b[i] <= DIGIT1:
            i += 1
    if i < n and (b[i] == E_LOW or b[i] == E_UP):
        pure_int = False
        i += 1
        if i < n and (b[i] == PLUS or b[i] == MINUS):
            i += 1
        while i < n and DIGIT0 <= b[i] <= DIGIT1:
            i += 1

    if i - start > _MAX_LITERAL:
        raise _Skip(40004)

    if pure_int and ndig <= 18:
        v = float(iv)
    else:
        try:
            v = float(b[start:i])
        except ValueError:
            raise _Skip(40004)
    if v != v or v == _INF or v == _NINF:
        raise _Skip(40007)
    return i, v


class _StackEvaluator:
    """单遍优先级栈求值器；实例每 parse 调用一个，栈跨语句复用。"""

    __slots__ = ("b", "n", "vals", "ops", "cu", "op_add", "op_sub",
                 "op_mul", "op_div")

    def __init__(self):
        self.b = b""
        self.n = 0
        self.vals = []
        self.ops = []
        self.cu = 0
        self.op_add = 0
        self.op_sub = 0
        self.op_mul = 0
        self.op_div = 0

    def run(self, b, n):
        self.b = b
        self.n = n
        self.vals.clear()
        self.ops.clear()
        self.cu = 0
        self.op_add = 0
        self.op_sub = 0
        self.op_mul = 0
        self.op_div = 0

        vals = self.vals
        ops = self.ops
        ws = WS
        i = 0
        depth = 0
        peak = 0
        seen = False
        need_operand = True

        while i < n:
            c = b[i]
            if c in ws:
                i += 1
                continue
            seen = True

            if DIGIT0 <= c <= DIGIT1 or c == DOT:
                i, v = _read_number(b, i, n)
                vals.append(v)
                need_operand = False
                continue

            if c == LPAREN:
                depth += 1
                if depth > _MAX_DEPTH:
                    raise ValueError(40002)
                if depth > peak:
                    peak = depth
                ops.append(LPAREN_OP)
                i += 1
                need_operand = True
                continue

            if c == RPAREN:
                if depth == 0:
                    raise ValueError(40001)
                depth -= 1
                while ops and ops[-1] != LPAREN_OP:
                    self._reduce()
                if not ops:
                    raise ValueError(40001)
                ops.pop()  # 弹出 '('
                i += 1
                need_operand = False
                continue

            if c == PLUS or c == MINUS:
                if need_operand:
                    # 一元符号位置：'-' 计数并压一元负号；'+' 透明。
                    if c == MINUS:
                        self.cu += 1
                        ops.append(UNEG)
                    i += 1
                    need_operand = True
                    continue
                code = ADD if c == PLUS else SUB
                self._push_binary(code)
                i += 1
                need_operand = True
                continue

            if c == STAR or c == SLASH:
                if need_operand:
                    raise _Skip(40005)
                code = MUL if c == STAR else DIV
                self._push_binary(code)
                i += 1
                need_operand = True
                continue

            # 允许字符集之外的字节。
            raise _Skip(40003)

        if depth != 0:
            raise ValueError(40001)
        if not seen:
            return None
        if need_operand:
            raise _Skip(40005)

        while ops:
            self._reduce()
        if len(vals) != 1:
            raise _Skip(40005)
        v = vals[0]
        if v != v or v == _INF or v == _NINF:
            raise _Skip(40007)
        return v, peak, self.cu, self.op_add, self.op_sub, self.op_mul, self.op_div

    def _push_binary(self, code):
        prec = _PREC[code]
        ops = self.ops
        while ops:
            top = ops[-1]
            if top == LPAREN_OP or _PREC[top] < prec:
                break
            self._reduce()
        ops.append(code)

    def _reduce(self):
        ops = self.ops
        vals = self.vals
        op = ops.pop()
        if op == UNEG:
            if not vals:
                raise _Skip(40005)
            v = -vals.pop()
            if v != v or v == _INF or v == _NINF:
                raise _Skip(40007)
            vals.append(v)
            return
        if len(vals) < 2:
            raise _Skip(40005)
        r = vals.pop()
        l = vals.pop()
        if op == ADD:
            self.op_add += 1
            v = l + r
        elif op == SUB:
            self.op_sub += 1
            v = l - r
        elif op == MUL:
            self.op_mul += 1
            v = l * r
        else:  # DIV
            self.op_div += 1
            if r == 0.0:
                raise _Skip(40006)
            v = l / r
        if v != v or v == _INF or v == _NINF:
            raise _Skip(40007)
        vals.append(v)


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["stmts"] = 0


def stats():
    """返回本模块计数器的副本：已消费字节数、暂存峰值字节数、已求值语句数。"""
    return dict(_STATS)


def parse(chunks):
    """流式解析字节片段可迭代对象，返回八项统计字典。

    致命畸形（40001/40002）抛 ``ValueError(code)`` 终止整条流；
    跳过型畸形在内部计数后继续。
    """
    carry = getattr(_TLS, "buf", None)
    if carry is None:
        carry = bytearray()
        _TLS.buf = carry
    carry.clear()

    evaluator = _StackEvaluator()

    n_stmts = 0
    n_skipped = 0
    skip_codes = [0, 0, 0, 0, 0]
    max_depth = 0
    ops = [0, 0, 0, 0]
    unary = 0

    # Kahan 补偿求和（分别针对取值与绝对值），O(1) 状态。
    sum_v = 0.0
    comp_v = 0.0
    sum_a = 0.0
    comp_a = 0.0

    consumed = 0
    stage_peak = 0
    over_long = False

    for chunk in chunks:
        if not chunk:
            continue
        consumed += len(chunk)
        start = 0
        clen = len(chunk)

        while True:
            k = chunk.find(SEMI_B, start)
            if k < 0:
                # 本片段剩余部分全部属于当前未结束语句。
                if not over_long:
                    carry.extend(chunk[start:clen])
                    blen = len(carry)
                    if blen > stage_peak:
                        stage_peak = blen
                    if blen > _MAX_STMT:
                        over_long = True
                        carry.clear()
                break

            # 分号前的一段是当前语句在本片内的最后部分。
            seg = chunk[start:k]
            if not over_long:
                carry.extend(seg)
                blen = len(carry)
                if blen > stage_peak:
                    stage_peak = blen
                if blen > _MAX_STMT:
                    over_long = True
                    carry.clear()

            # ---- 一条语句结清 ----
            if over_long:
                # 超过 4000 字节的整条语句按语法错误（40005）丢弃。
                n_skipped += 1
                skip_codes[2] += 1
            else:
                slen = len(carry)
                try:
                    r = evaluator.run(carry, slen)
                except _Skip as e:
                    n_skipped += 1
                    skip_codes[e.code - 40003] += 1
                except ValueError:
                    # 40001 / 40002 致命：原样终止整条流。
                    raise
                else:
                    if r is not None:
                        v, paren_peak, cu, a0, a1, a2, a3 = r
                        n_stmts += 1
                        if paren_peak > max_depth:
                            max_depth = paren_peak
                        ops[0] += a0
                        ops[1] += a1
                        ops[2] += a2
                        ops[3] += a3
                        unary += cu

                        y = v - comp_v
                        t = sum_v + y
                        comp_v = (t - sum_v) - y
                        sum_v = t

                        av = -v if v < 0.0 else v
                        y = av - comp_a
                        t = sum_a + y
                        comp_a = (t - sum_a) - y
                        sum_a = t

            carry.clear()
            over_long = False
            start = k + 1

    # 流尾无分号的残句：静默丢弃（carry 中残留的前缀下次调用开头清空）。

    _STATS["bytes"] = consumed
    _STATS["staging"] = stage_peak
    _STATS["stmts"] = n_stmts

    return {
        "stmts": n_stmts,
        "skipped": n_skipped,
        "skip_codes": skip_codes,
        "max_depth": max_depth,
        "ops": ops,
        "unary": unary,
        "value_sum": sum_v,
        "abs_sum": sum_a,
    }
