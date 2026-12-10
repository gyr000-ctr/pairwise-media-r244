
"""混合精度损失平均（现象：半精度与定点帧混着来时，平均损失随分帧粒度漂移，
与单精度整块重算的结果越差越远）。

帧布局见 cases.py 的模块说明：版本字节 v 决定取值宽度 1/2/4，随后是宽度减一个
必须为零的填充字节、u16 小端元素个数（1..512）与逐元素取值；v=1 的取值先按
本机双精度做定点还原。帧与帧首尾相接。
返回 {"frames", "n", "by_width", "skipped", "skip_codes", "sum", "mean", "abs_sum"}：
帧数、取值总个数、三种宽度各自的帧数、被跳过的帧数、六类编号各自计数、
取值总和、平均值（无取值时为 0.0）、绝对值之和。
错误码：40001 版本字节不属于 1/2/3、40002 填充字节非零、40003 元素个数为零、
40004 元素个数超过 512 属致命型，终止整条流；40005 帧内含 NaN 或无穷、
40006 单帧取值绝对值之和超过 1e30 属跳过型，整帧丢弃并计数后继续。
流末尾不足一帧的残字节静默丢弃，不报错。
"""

_STATS = {"bytes": 0, "staging": 0, "frames": 0}


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["frames"] = 0


def stats():
    """返回本模块计数器：已消费字节数、暂存区峰值字节数、已提交帧数。"""
    return dict(_STATS)


def accumulate(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回 {"frames", "n", "by_width", "skipped", "skip_codes", "sum", "mean",
    "abs_sum"}。
    """
    raise NotImplementedError
