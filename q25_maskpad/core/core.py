"""补齐批统计汇总（现象：变长样本按桶长补齐后，被掩掉的位置也被算进均值，
桶长一换统计量就整体偏移，掩码里残留的坏值还会把整批带崩）。

帧布局见 cases.py 的模块说明：版本字节决定取值宽度 1/2/4，随后是必须为零的
填充字节、u16 小端有效长度、u16 小端桶长度（1..512）、按低位在前的掩码
（1 表示该位置有效，超出桶长的位必须为零）与桶长度个逐元素取值；
v=1 的取值先按本机双精度做定点还原。帧与帧首尾相接。

实现要点
--------
* ``accumulate`` 是单次流式状态机：任意切分的片段按到达顺序拼接解析，跨片只
  在一块按需增长、帧间 ``clear`` 后原地复用的暂存区里保留“当前这一帧”的前缀
  （逻辑上界即最大帧 2120 字节）；完整帧直接在输入片段上以偏移解析，不复制
  整段输入，也不保存历史帧。
* 统计口径与两份只读参照（check.exact 的 Fraction 精确累加与 witness 的字节码
  参照）逐条对齐：致命码 40001/40002/40003/40004 立即终止整条流；跳过码
  40005/40006 仅丢弃当前帧并计数后继续；流末尾不足一帧的残字节静默丢弃。
* 数值上：全掩码帧直接交给 C 实现的 ``math.fsum``（半/单精度取值先经
  memoryview 零拷贝转成同宽视图）做精确舍入求和；带掩码帧用生成器把“仅
  mask=1 的位置”喂给同一个 ``math.fsum``；帧间再用 Shewchuk 部分和表合并，
  保证 1e20 混排、近零抵消、次正规尺度下相对误差远小于 1e-12。
* 仅使用 Python 标准库；无第三方依赖、无线程间可变共享状态（计数器除外，
  仅作遥测且 GIL 下不影响结果），可被多线程并发调用。
"""

import math

_STATS = {"bytes": 0, "staging": 0, "frames": 0}

# 版本字节 -> 每元素字节宽度
_WIDTH = {1: 1, 2: 2, 3: 4}
# 宽度 -> memoryview.cast 的原生格式（验收环境为小端 x86，与线格式 <b/<e/<f 一致）
_FMT = {1: "b", 2: "e", 4: "f"}
_MAX_BUCKET = 512
# 最大帧 = 版本1 + 至多3填充 + 4 长度字段 + ceil(512/8)=64 掩码 + 512*4 取值
_MAX_FRAME = 1 + 3 + 4 + 64 + 512 * 4  # 2120

_CODE_VERSION = 40001
_CODE_PAD = 40002
_CODE_COUNT = 40003
_CODE_BUCKET = 40004
_CODE_NONFINITE = 40005
_CODE_OVERRUN = 40006
_FATAL_BELOW = 40005  # code < 40005 均为致命型

_INF = float("inf")
_NINF = float("-inf")


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["frames"] = 0


def stats():
    """返回本模块计数器：已消费字节数、暂存区峰值字节数、已提交帧数。"""
    return dict(_STATS)


def _add_partial(partials, x):
    """把 x 并入 Shewchuk/``math.fsum`` 风格的非重叠双精度部分和表。

    表始终很小（同尺度流通常只有 1~2 个元素），表示当前累加的精确有理和；
    结束时再对表调用一次 ``math.fsum`` 即得正确舍入的总和。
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
    if i < len(partials):
        del partials[i:]
    partials.append(x)


def _parse_header(buf, base, length):
    """解析并校验帧头。

    ``buf[base:]`` 至少有 ``length`` 字节可用。返回六元组
    ``(w, valid, bucket, maskoff, vo, need)``；若连帧头都不完整返回 None。
    所有致命畸形在这里直接抛 ``ValueError(对应编号)``。
    """
    v = buf[base]
    if v not in (_WIDTH):  # 键恰为 1/2/3
        raise ValueError(_CODE_VERSION)
    w = _WIDTH[v]
    head = w + 4
    if length < head:
        return None
    for t in range(1, w):
        if buf[base + t] != 0:
            raise ValueError(_CODE_PAD)
    valid = buf[base + w] | (buf[base + w + 1] << 8)
    bucket = buf[base + w + 2] | (buf[base + w + 3] << 8)
    if bucket == 0 or bucket > _MAX_BUCKET:
        raise ValueError(_CODE_BUCKET)
    if valid > bucket:
        raise ValueError(_CODE_COUNT)
    masklen = (bucket + 7) >> 3
    maskoff = w + 4
    vo = maskoff + masklen
    need = vo + bucket * w
    return (w, valid, bucket, maskoff, vo, need)


def _process_frame(buf, base, hdr):
    """处理一个已完整到达的帧，返回 ``(frame_sum, frame_abs_sum, masked_positions)``。

    掩码超长位置置位 -> ValueError(40006)；置位数与 valid 不符 ->
    ValueError(40003)（致命）；mask=1 位置含 NaN/无穷 -> ValueError(40005)。
    """
    w, valid, bucket, maskoff, vo, _need = hdr
    masklen = (bucket + 7) >> 3
    mask = int.from_bytes(buf[base + maskoff:base + maskoff + masklen], "little")
    if mask >> bucket:
        raise ValueError(_CODE_OVERRUN)
    if mask.bit_count() != valid:
        raise ValueError(_CODE_COUNT)

    body = memoryview(buf)[base + vo:base + vo + bucket * w].cast(_FMT[w])
    mbase = base + maskoff
    full_mask = (1 << bucket) - 1

    if mask == full_mask:
        # 全部位置有效：无需逐位掩码遍历，求和交给 C 实现的 math.fsum。
        if w == 1:
            # int8/128 是二进有理数；单帧内部分和 K/128（|K|<=512*127）
            # 可被 float64 精确表示，顺序累加即精确。
            s = 0.0
            a = 0.0
            for x in body:
                xf = x / 128.0
                s += xf
                a += xf if xf >= 0.0 else -xf
            return s, a, 0

        # w==2（fp16）/w==4（fp32）：解码值本身都是精确的 float64。
        # 单帧最多 512 个值，绝对值之和不超过 512*FLT_MAX ~ 1.7e41，
        # 远低于 float64 上限，故 fsum 结果非有限当且仅当输入含 NaN/无穷
        # （fsum 遇到 +inf 与 -inf 相加会抛 ValueError，同样归为 40005）。
        try:
            s = math.fsum(body)
        except ValueError:
            raise ValueError(_CODE_NONFINITE)
        if not math.isfinite(s):
            raise ValueError(_CODE_NONFINITE)
        a = math.fsum(map(abs, body))
        return s, a, 0

    # 带掩码帧：只遍历 mask=1 的位置；生成器内完成有限性校验并把取值交给
    # math.fsum 做精确求和，绝对值在同一遍遍历中以非负标量累加。
    abs_box = [0.0]

    def _kept():
        for p in range(bucket):
            if buf[mbase + (p >> 3)] & (1 << (p & 7)):
                x = body[p]
                if w == 1:
                    x = x / 128.0
                if x != x or x == _INF or x == _NINF:
                    raise ValueError(_CODE_NONFINITE)
                abs_box[0] += x if x >= 0.0 else -x
                yield x

    s = math.fsum(_kept())
    return s, abs_box[0], bucket - valid


def accumulate(chunks):
    """消费任意切分的字节片段可迭代对象，返回补齐批统计字典。

    返回键：``frames, n, masked, skipped, skip_codes, sum, mean, abs_sum``。
    致命畸形抛 ``ValueError(错误码)`` 并终止整条流；跳过型畸形计数后继续。
    本函数无跨调用可变状态，可被多线程并发调用（模块级 ``_STATS`` 仅遥测）。
    """
    frames = 0
    n_valid = 0
    n_masked = 0
    skipped = 0
    skip_codes = [0, 0, 0, 0, 0, 0]

    sum_parts = []
    abs_parts = []

    # 复用的当前帧暂存区：只在帧跨片时承载“当前这一帧”的前缀，按实际需要
    # 增长，帧提交后 clear 并保留容量原地复用；任何时刻都不超过最大帧长。
    stage = bytearray()
    hdr = None  # 已解析的当前帧头六元组；None 表示暂存区里还没有完整帧头
    staging_peak = 0
    total_bytes = 0

    def commit(buf, base, h):
        nonlocal frames, n_valid, n_masked, skipped
        try:
            frame_sum, frame_abs, masked_pos = _process_frame(buf, base, h)
        except ValueError as exc:
            code = exc.args[0] if exc.args else 0
            if not isinstance(code, int) or code < _FATAL_BELOW:
                # 理论上不会出现：_process_frame 只抛数字编号；保守按致命处理。
                raise
            skipped += 1
            skip_codes[code - _CODE_VERSION] += 1
            return
        frames += 1
        n_valid += h[1]
        n_masked += masked_pos
        _add_partial(sum_parts, frame_sum)
        _add_partial(abs_parts, frame_abs)

    for chunk in chunks:
        total_bytes += len(chunk)
        ci = 0
        clen = len(chunk)
        while ci < clen:
            if not stage and hdr is None:
                # 帧边界：尽量直接在当前片段上解析，避免整帧复制。
                h = _parse_header(chunk, ci, clen - ci)
                if h is None:
                    # 连帧头都不完整：把剩余前缀收进暂存区等下一片。
                    # 经 memoryview 直接拷入新建 bytearray，不产生整段 bytes 临时副本。
                    stage = bytearray(memoryview(chunk)[ci:clen])
                    if len(stage) > staging_peak:
                        staging_peak = len(stage)
                    ci = clen
                    break
                need = h[5]
                if clen - ci < need:
                    # 帧体跨片：把当前片段里的帧前缀收进暂存区。
                    stage = bytearray(memoryview(chunk)[ci:clen])
                    hdr = h
                    if len(stage) > staging_peak:
                        staging_peak = len(stage)
                    ci = clen
                    break
                # 整帧位于当前片段：零拷贝解析提交。
                commit(chunk, ci, h)
                ci += need
            else:
                # 暂存区持有上一片留下的当前帧前缀，从当前片段补齐所需字节。
                if hdr is None:
                    target = _WIDTH[stage[0]] + 4  # head = w+4
                else:
                    target = hdr[5]
                want = target - len(stage)
                take = clen - ci
                if take > want:
                    take = want
                if take == 1:
                    stage.append(chunk[ci])
                elif take > 0:
                    stage.extend(memoryview(chunk)[ci:ci + take])
                ci += take
                if len(stage) > staging_peak:
                    staging_peak = len(stage)
                if hdr is None and len(stage) >= _WIDTH[stage[0]] + 4:
                    hdr = _parse_header(stage, 0, len(stage))
                if hdr is not None and len(stage) >= hdr[5]:
                    # 当前帧在复用暂存区中完整：提交后清空，下一帧直接从
                    # 当前片段剩余部分继续（外层 while 回到直解路径）。
                    commit(stage, 0, hdr)
                    stage.clear()
                    hdr = None

    total_sum = math.fsum(sum_parts) if sum_parts else 0.0
    total_abs = math.fsum(abs_parts) if abs_parts else 0.0
    mean = total_sum / n_valid if n_valid else 0.0

    # 遥测计数器（并发调用下的自增可能丢失仅用于观测的增量，不影响返回值）。
    _STATS["bytes"] += total_bytes
    _STATS["frames"] += frames
    if staging_peak > _STATS["staging"]:
        _STATS["staging"] = staging_peak

    return {
        "frames": frames,
        "n": n_valid,
        "masked": n_masked,
        "skipped": skipped,
        "skip_codes": skip_codes,
        "sum": total_sum,
        "mean": mean,
        "abs_sum": total_abs,
    }
