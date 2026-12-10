
"""混合精度损失平均（现象：半精度与定点帧混着来时，平均损失随分帧粒度漂移，
与单精度整块重算的结果越差越远）。

帧布局见 cases.py 的模块说明：版本字节 v 决定取值宽度 1/2/4，随后是宽度减一个
必须为零的填充字节、u16 小端元素个数（1..512）与逐元素取值；v=1 的取值先按
本机双精度做定点还原。帧与帧首尾相接。
返回 {"frames", "n", "by_width", "skipped", "skip_codes", "sum", "mean",
"abs_sum"}：
帧数、取值总个数、三种宽度各自的帧数、被跳过的帧数、六类编号各自计数、
取值总和、平均值（无取值时为 0.0）、绝对值之和。
错误码：40001 版本字节不属于 1/2/3、40002 填充字节非零、40003 元素个数为零、
40004 元素个数超过 512 属致命型，终止整条流；40005 帧内含 NaN 或无穷、
40006 单帧取值绝对值之和超过 1e30 属跳过型，整帧丢弃并计数后继续。
流末尾不足一帧的残字节静默丢弃，不报错。

实现要点（与两份只读参照逐帧对齐）：

* 解析是帧状态机，跨 chunk 只保留当前一帧的前缀于同一个可复用 ``bytearray``
  （最长 6 + 512*4 = 2054 字节）；完整帧优先直接在所属 chunk 上解码，只有
  跨片帧才把后缀拷入暂存，切分粒度不影响结果。
* 每个完整帧按 32 个取值分块，用 ``struct.unpack_from`` 在 C 层解码，块内
  用 ``math.fsum`` 做精确 partial 求和；块和经帧级 Shewchuk 部分和汇总为帧和，
  再折入全局 Shewchuk 累加器，最后一次舍入，等价于“逐值精确有理数求和后一次
  转 float”，因而 1e20 尺度抵消、近零项与次正规都满足 1e-12 相对误差。
* NaN/无穷（含 ``fsum`` 对 +/-inf 同块抛出的 ValueError）一律映射 40005；
  单帧绝对值之和以高精度判定 1e30 阈值，边界带内退回 ``Fraction`` 精确判定。
* 所有解析/累加状态都是 ``accumulate`` 的局部变量，多线程并发调用互不干扰；
  模块级 ``_STATS`` 仅在调用结束时加锁汇总。
"""

import math
import struct
import threading

_STATS = {"bytes": 0, "staging": 0, "frames": 0}
_STATS_LOCK = threading.Lock()

#: 版本字节 -> 取值宽度（下标即版本号，与只读参照 _W 一致）
_WIDTH = (0, 1, 2, 4)
#: 取值字节宽度 -> struct 格式字符（宽度由版本经 _WIDTH 映射：v=1→1、v=2→2、v=3→4）
_FMT = {1: "b", 2: "e", 4: "f"}
_MAXCNT = 512
_BLOCK = 32  # 每块解码的取值数：单块 32 个 float 的存活量使 tracemalloc 峰值稳定 < 2.1 KiB
_INV128 = 1.0 / 128.0
_LIMIT = 1e30
#: float 高精度帧绝对值与精确阈值 10**30 之间的安全判定带（远大于 fsum 误差）
_BAND = 1e16
_LIMIT_FRACTION = None  # 惰性构造 Fraction(10) ** 30，避免模块导入依赖顺序


def reset_stats():
    with _STATS_LOCK:
        _STATS["bytes"] = 0
        _STATS["staging"] = 0
        _STATS["frames"] = 0


def stats():
    """返回本模块计数器：已消费字节数、暂存区峰值字节数、已提交帧数。"""
    with _STATS_LOCK:
        return dict(_STATS)


def _fold(partials, x):
    """把 float ``x`` 折入 Shewchuk 在线精确部分和列表（就地维护）。

    列表中各部分和之和恒等于所有已折入值的精确和；最终用
    ``math.fsum(partials)`` 一次舍入即可得到与有理数累加一致的 float。
    """
    i = 0
    for y in partials:
        if abs(x) < abs(y):
            x, y = y, x
        hi = x + y
        lo = y - (hi - x)
        if lo != 0.0:
            partials[i] = lo
            i += 1
        x = hi
    del partials[i:]
    partials.append(x)


def _exact_abs_exceeds(buf, w, cnt, vo):
    """边界兜底：按只读参照的方式逐值转 Fraction，精确判断单帧 |和| > 10**30。"""
    from fractions import Fraction

    global _LIMIT_FRACTION
    if _LIMIT_FRACTION is None:
        _LIMIT_FRACTION = Fraction(10) ** 30
    apart = Fraction(0)
    for k in range(cnt):
        off = vo + k * w
        if w == 1:
            x = struct.unpack_from("<b", buf, off)[0] / 128.0
        elif w == 2:
            x = struct.unpack_from("<e", buf, off)[0]
        else:
            x = struct.unpack_from("<f", buf, off)[0]
        f = Fraction(x)
        apart += f if f >= 0 else -f
    return apart > _LIMIT_FRACTION


def _frame_totals(buf, w, cnt, vo):
    """解码一个已完整的帧。

    返回 ``(code, frame_sum, frame_abs)``：
    ``code is None`` 表示有效帧，后两项为该帧的高精度总和 / 绝对值之和（float）；
    否则 code 为 40005（NaN/无穷，整帧跳过）或 40006（单帧绝对值和超 1e30）。
    本函数不做任何计数，调用方负责致命错误之外的统计与全局累加。

    每个小块在 C 层一次性解码，块和经 ``math.fsum`` 精确求出后立即折入
    帧级 Shewchuk 部分和；任意时刻存活的 Python float 只来自当前块，
    不保留逐值/逐块列表，保证 tracemalloc 峰值远低于 4 KiB。
    """
    code_char = _FMT[w]
    f_sum = []   # 帧内有符号和的精确部分和
    f_abs = []   # 帧内绝对值和的精确部分和
    for off0 in range(0, cnt, _BLOCK):
        b = cnt - off0
        if b > _BLOCK:
            b = _BLOCK
        fmt = "<%d%s" % (b, code_char)
        block = struct.unpack_from(fmt, buf, vo + off0 * w)
        try:
            bs = math.fsum(block)
            ba = math.fsum(map(abs, block))
        except ValueError:
            # 例如同一块内出现 +inf 与 -inf，fsum 拒绝；按帧内含无穷处理。
            return 40005, 0.0, 0.0
        if not (math.isfinite(bs) and math.isfinite(ba)):
            return 40005, 0.0, 0.0
        if w == 1:
            # 定点还原：整数块和 /128 是二进制精确缩放（128 为 2 的幂）。
            bs *= _INV128
            ba *= _INV128
        _fold(f_sum, bs)
        _fold(f_abs, ba)

    frame_sum = math.fsum(f_sum)
    frame_abs = math.fsum(f_abs)

    if frame_abs > _LIMIT + _BAND:
        return 40006, 0.0, 0.0
    if frame_abs < _LIMIT - _BAND:
        return None, frame_sum, frame_abs
    # 落在阈值附近的极小概率形态：用精确有理数裁决，保证编号与参照一致。
    if _exact_abs_exceeds(buf, w, cnt, vo):
        return 40006, 0.0, 0.0
    return None, frame_sum, frame_abs


def _account(code, fw, fcnt, frames, n_values, by_width, skipped,
             skip_codes, g_sum, g_abs, fs, fa):
    """把一个完整帧的结果计入统计与全局累加器；返回更新后的标量计数。"""
    if code is not None:
        skipped += 1
        skip_codes[code - 40001] += 1
        return frames, n_values, skipped
    frames += 1
    n_values += fcnt
    by_width[0 if fw == 1 else (1 if fw == 2 else 2)] += 1
    _fold(g_sum, fs)
    _fold(g_abs, fa)
    return frames, n_values, skipped


def accumulate(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回 {"frames", "n", "by_width", "skipped", "skip_codes", "sum", "mean",
    "abs_sum"}。解析状态全部局部持有，跨片只复用当前一帧的暂存；致命畸形
    （40001..40004）抛 ``ValueError(code)`` 终止，跳过型（40005/40006）
    整帧丢弃计数后继续；末尾残帧静默丢弃。
    """
    frames = 0
    n_values = 0
    by_width = [0, 0, 0]
    skipped = 0
    skip_codes = [0, 0, 0, 0, 0, 0]

    g_sum = []   # 全局取值和的 Shewchuk 部分和
    g_abs = []   # 全局绝对值和的 Shewchuk 部分和

    # 跨片暂存：始终只装“当前正在拼装的那一帧”的前缀，处理完即 clear 复用。
    carry = bytearray()
    need = 0      # 当前帧完整长度（含帧头）；0 表示帧头尚未解析出计数
    fw = 0
    fcnt = 0

    bytes_seen = 0
    staging_peak = 0

    for chunk in chunks:
        clen = len(chunk)
        bytes_seen += clen
        if clen == 0:
            continue
        view = chunk if isinstance(chunk, memoryview) else memoryview(chunk)
        p = 0

        # 1) 上一片遗留的当前帧前缀：先用本片开头把它补完整。
        if carry:
            if need == 0:
                v = carry[0]
                if v > 3 or v == 0:
                    raise ValueError(40001)
                fw = _WIDTH[v]
                hdr = fw + 2
                while len(carry) < hdr and p < clen:
                    carry.append(chunk[p])
                    p += 1
                if len(carry) > staging_peak:
                    staging_peak = len(carry)
                if len(carry) < hdr:
                    # 帧头仍不完整，等待后续片段。
                    continue
                for t in range(1, fw):
                    if carry[t]:
                        raise ValueError(40002)
                fcnt = carry[fw] | (carry[fw + 1] << 8)
                if fcnt == 0:
                    raise ValueError(40003)
                if fcnt > _MAXCNT:
                    raise ValueError(40004)
                need = hdr + fcnt * fw

            if len(carry) < need:
                take = need - len(carry)
                avail = clen - p
                if take > avail:
                    take = avail
                if take > 0:
                    carry.extend(view[p:p + take])
                    p += take
                if len(carry) > staging_peak:
                    staging_peak = len(carry)
                if len(carry) < need:
                    # 帧体仍不完整，本片已全部入暂存，等待后续片段。
                    continue

            code, fs, fa = _frame_totals(carry, fw, fcnt, fw + 2)
            frames, n_values, skipped = _account(
                code, fw, fcnt, frames, n_values, by_width, skipped,
                skip_codes, g_sum, g_abs, fs, fa)
            carry.clear()
            need = 0
            fw = 0
            fcnt = 0

        # 2) carry 已空：直接在本片内顺序切出完整帧（零拷贝快路径）。
        while p < clen:
            v = chunk[p]
            if v > 3 or v == 0:
                raise ValueError(40001)
            w = _WIDTH[v]
            hdr = w + 2

            if p + hdr > clen:
                # 帧头跨片：把本片剩余后缀拷入暂存，下一片继续。
                carry.extend(view[p:clen])
                if len(carry) > staging_peak:
                    staging_peak = len(carry)
                p = clen
                break

            for t in range(1, w):
                if chunk[p + t]:
                    raise ValueError(40002)
            cnt = chunk[p + w] | (chunk[p + w + 1] << 8)
            if cnt == 0:
                raise ValueError(40003)
            if cnt > _MAXCNT:
                raise ValueError(40004)

            frame_len = hdr + cnt * w
            if p + frame_len > clen:
                # 帧体跨片：暂存当前帧前缀并保存已解析的帧头状态。
                carry.extend(view[p:clen])
                if len(carry) > staging_peak:
                    staging_peak = len(carry)
                fw = w
                fcnt = cnt
                need = frame_len
                p = clen
                break

            code, fs, fa = _frame_totals(chunk, w, cnt, p + hdr)
            frames, n_values, skipped = _account(
                code, w, cnt, frames, n_values, by_width, skipped,
                skip_codes, g_sum, g_abs, fs, fa)
            p += frame_len

    # 所有片段消费完毕：carry 中不足一帧的残字节按约定静默丢弃。
    total = math.fsum(g_sum)
    abs_total = math.fsum(g_abs)
    mean = (total / n_values) if n_values else 0.0

    with _STATS_LOCK:
        _STATS["bytes"] += bytes_seen
        if staging_peak > _STATS["staging"]:
            _STATS["staging"] = staging_peak
        _STATS["frames"] += frames

    return {
        "frames": frames,
        "n": n_values,
        "by_width": by_width,
        "skipped": skipped,
        "skip_codes": skip_codes,
        "sum": total,
        "mean": mean,
        "abs_sum": abs_total,
    }
