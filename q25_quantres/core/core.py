
"""分位监视汇总（现象：同一条取样流换一个分辨率参数，报出的分位数就跳一截，
分批粒度一变也跟着跳）。

一条取样是 (取值, 权重)：取值是 0..4095 的整数，权重是 1..1024 的整数。
分辨率参数只允许 16、64、256、1024、4096 五档。
返回 {"n", "w_total", "skipped", "skip_codes", "p50", "p90", "p99", "mean", "top"}：
已收下的取样条数、权重总和、被跳过的条数、三类编号各自计数、
五成/九成/九成九分位（按权重累计的最近秩，没有取样时为 -1）、
加权均值（没有取样时为 0.0）、权重最大的取值（同权重取小取值，没有取样时为 -1）。
分位数定义：按取值升序累计权重，累计值首次达到 ceil(p/100 * 权重总和) 时的取值。
错误码：40001 分辨率参数不受支持、40002 取样条数超过 1048576 属致命型，终止本次调用；
40003 取值越界或不是整数、40004 权重越界或不是整数、40005 取样不是二元组属跳过型，
丢弃该条计数后继续。

实现不变量：
- 取值域固定为 0..4095，统计表在模块加载时一次性分配（4096 格定长数组），
  每次调用只读写既有格子、不新增任何统计表分配（_STATS["alloc"] 恒为 0），
  正常路径在收尾扫描时顺手清零、异常路径统一回滚清零，跨调用复用同一张表；
- 分位数只由“取值 -> 权重和”的聚合表决定，与注入批次、乱序顺序无关；
  分辨率参数只做合法性校验，不参与任何计算，换分辨率结果逐位相同；
- 加权均值用整数累计取值加权和与权重和，最后做一次双精度除法，
  与 Fraction 高精度参照同为正确舍入的 double，相对误差为机器 ulp 量级。
"""

import threading
from array import array

_KEYS = 4096
_MAXW = 1024
_MAXREC = 1048576
_RES = (16, 64, 256, 1024, 4096)

_STATS = {"calls": 0, "alloc": 0, "rows": 0}

# 统计表：定长 4096 格，下标即取值，格子存该取值的累计权重。
# 仅在模块加载时分配一次；任何调用都不再新建统计表（alloc 恒为 0）。
_table = array("q", [0]) * _KEYS
# 八线程并发时串行化对同一张复用表的访问，保证并发结果与单线程一致。
_lock = threading.Lock()


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0
    _STATS["rows"] = 0


def stats():
    """返回本模块计数器：调用次数、统计表新增分配次数、已收下取样条数。"""
    return dict(_STATS)


def _quantiles(samples, table):
    skipped = 0
    c40003 = 0
    c40004 = 0
    c40005 = 0
    n = 0
    w_total = 0
    sx = 0
    _int = int
    keys = _KEYS
    maxw = _MAXW
    maxrec = _MAXREC

    for rec in samples:
        # 40005：取样不是二元组（不可迭代 -> TypeError，长度不符 -> ValueError）
        try:
            k, wt = rec
        except (TypeError, ValueError):
            skipped += 1
            c40005 += 1
            continue
        # 40003：取值不是整数或越界（短路判定顺序与只读参照完全一致）
        if type(k) is not _int or k < 0 or k >= keys:
            skipped += 1
            c40003 += 1
            continue
        # 40004：权重不是整数或越界
        if type(wt) is not _int or wt < 1 or wt > maxw:
            skipped += 1
            c40004 += 1
            continue
        # 40002：合法取样条数超过 1048576，致命型，终止本次调用
        if n >= maxrec:
            raise ValueError(40002)
        table[k] = table[k] + wt
        n += 1
        w_total += wt
        sx += k * wt

    _STATS["rows"] += n

    if n == 0:
        # 没有任何合法取样：统计表未被写过，无需清零
        return {
            "n": 0,
            "w_total": 0,
            "skipped": skipped,
            "skip_codes": [c40003, c40004, c40005],
            "p50": -1,
            "p90": -1,
            "p99": -1,
            "mean": 0.0,
            "top": -1,
        }

    # 最近秩：ceil(p/100 * w_total) = (p*w_total + 99) // 100
    r50 = (50 * w_total + 99) // 100
    r90 = (90 * w_total + 99) // 100
    r99 = (99 * w_total + 99) // 100
    p50 = -1
    p90 = -1
    p99 = -1
    cum = 0
    top = -1
    top_w = -1

    # 按取值升序扫一遍即可同时得到三个分位、最重取值，并顺手清零复用表。
    for k in range(keys):
        w = table[k]
        table[k] = 0
        if w:
            cum += w
            if p50 < 0 and cum >= r50:
                p50 = k
            if p90 < 0 and cum >= r90:
                p90 = k
            if p99 < 0 and cum >= r99:
                p99 = k
            if w > top_w:
                top_w = w
                top = k

    # 整数精确累计后的双精度除法：与 float(Fraction(sx, w_total)) 同为
    # 正确舍入结果，相对误差在 1e-12 之内。
    return {
        "n": n,
        "w_total": w_total,
        "skipped": skipped,
        "skip_codes": [c40003, c40004, c40005],
        "p50": p50,
        "p90": p90,
        "p99": p99,
        "mean": sx / w_total,
        "top": top,
    }


def quantiles(samples, resolution):
    """samples: 取样流（可迭代，只能顺序取一次）；resolution: 分辨率参数。

    返回 {"n", "w_total", "skipped", "skip_codes", "p50", "p90", "p99",
    "mean", "top"}。
    """
    if resolution not in _RES:
        raise ValueError(40001)

    with _lock:
        _STATS["calls"] += 1
        table = _table
        try:
            return _quantiles(samples, table)
        except BaseException:
            # 任何异常退出（含 40002 致命型、上游迭代器自身抛错）都必须把
            # 复用表恢复成全零，否则下一次调用会读到脏桶，违反“之后仍可继续”。
            for j in range(_KEYS):
                table[j] = 0
            raise
