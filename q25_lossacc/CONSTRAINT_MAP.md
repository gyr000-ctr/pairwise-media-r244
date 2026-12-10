# 约束核对表：q25_lossacc

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试 = 约束未完成；改动检查脚本或测试即视为对应约束未完成。**

本次实现只改动 `core/core.py`（入口签名与 `_STATS/reset_stats/stats` 约定保持不变），
未改动 `check.py`、`cases.py`、`witness.py`、`bench.py`。
测量环境：`python` = Python 3.12.16（`/home/gyr/.local/bin/python`，与 witness
marshal 字节码同版本），Linux WSL2，12 核。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 三种取值宽度混排与整块/逐字节/帧头边界/随机 1000 组切分下六项输出一致 | `core/core.py:170-316` 流式帧状态机；零拷贝整帧快路径 `core/core.py:253-294`；跨片拼装 `core/core.py:204-251`；逐帧解码 `core/core.py:106-152`；返回八项字典 `core/core.py:307-316` | `check.py:206-231`（七类语料 × whole/byte/edge/random(2/7/1000)，同时比对 `exact` 与 `witness`） | `cd q25_lossacc && python check.py` → 退出码 0，末行 `OK lossacc`（连续 6 次运行均退出 0） |
| C2 | 短流穷举全部切点（版本、填充、计数、取值中间）结果一致 | 同一状态机与 `cases.split("edge")` 的切点集合；暂存复用 `bytearray`（`core/core.py:188`），任意切点只改变搬运次数 | `check.py:224-231`（mix13 每 3 字节两切点；tiny 全切点 i≤j 三元切分 465 组）；另加 951 组随机/畸形对抗比对（含 byte 模式）全部通过 | 对抗脚本输出 `TOTAL cmp groups: 951` / `FUZZ ALL PASS`；`python check.py` → `OK lossacc` |
| C3 | 1e20 尺度混排、近零抵消、次正规与跨单精度上限累计与高精度参照相对误差 ≤1e-12 | Shewchuk 在线部分和 `_fold`（`core/core.py:65-82`）；块内 `math.fsum`（`core/core.py:121-143`）；全局一次舍入 `core/core.py:297-298`；int8 精确 /128 缩放 `core/core.py:135-138`；阈值边界 Fraction 兜底 `core/core.py:85-103,145-151` | `check.py:233-237`（scale/cancel/subnormal × whole/byte/edge，双参照） | `bench.py` 原始行 `case=cancel bytes=68 frames=4 values=14 staging=0 ms=0.009 sum=10.0078125`、`case=subnormal ... sum=2.384185791015625e-07`；951 组对抗相对 `exact(Fraction)` 最大相对差 `7.545e-16`（≤1e-12） |
| C4 | 尾部残帧按前缀丢弃不报错；已消费字节数与帧计数自报一致 | 循环结束后 `carry` 残帧不处理即丢弃（`core/core.py:292-296`）；字节/帧计数加锁汇总 `core/core.py:301-305`；`stats()` `core/core.py:59-62` | `check.py:277-294`（good 截断 1/3/半/0/len-1；资源档 `st["bytes"]==len(blob)`、`st["frames"]==got["frames"]`） | 资源测量原始行：`4KB: ... bytes_consumed=2052 frames=48 got_frames=48`；`1MB: ... bytes_consumed=1048576 frames=510 got_frames=510`；`4MB: ... bytes_consumed=4194304 frames=2042 got_frames=2042` |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值与暂存峰值 ≤4 KB，暂存只留当前一帧 | `_BLOCK=32`（`core/core.py:44`）限制单块 float 存活；暂存为单个复用 `bytearray`，最长一帧 `6+512*4=2054` 字节，处理完 `clear()`（`core/core.py:248`）；无逐值/逐块留存列表 | `check.py:280-295`（`tracemalloc` 峰值 + `stats()["staging"]` 双阈值 4096） | 用 `check.peak_of` 同法实测：`4KB: tracemalloc_peak=2179 B ... staging_peak=0`；`1MB: tracemalloc_peak=2077 B ... staging_peak=1036`；`4MB: tracemalloc_peak=1657 B ... staging_peak=36`（均 < 4096）；`python check.py` 该节无 FAIL |
| C6 | 吞吐 ≥ 只读参照 20 倍，规模放大 10 倍每字节耗时涨幅 ≤10%；8 线程并发一致 | 热路径为 `struct.unpack_from` 批量 C 解码 + `math.fsum` C 求和（`core/core.py:121-143`），解析为线性单遍；无 Fraction/逐字节循环；状态全局部变量，`_STATS` 加锁 | `check.py:297-321`（best_pair reps=5 交错计时；per_unit_pair reps=11，8 帧 vs 80 帧）；`check.py:323-350`（8 线程 Barrier 并发） | `check.best_pair` 同法实测：`PERF GATE: witness_min=22.124 ms core_min=0.714 ms ratio=30.99 (need >= 20)`；`SCALE GATE: per-byte small=8.853 ns big=8.581 ns rise=-3.08% (need <= 10%)`；`python bench.py`：`bulk bytes=37513 values=16384 values_per_s=23570238`；`python check.py` 七节（含 8 线程）通过 |
| C7 | 畸形逐类唯一编号，跳过型继续 / 致命型终止，之后入口仍可继续 | 40001 版本 `core/core.py:208-209,256-257`；40002 填充 `core/core.py:220-222,269-271`；40003 计数零 `core/core.py:224-225,273-274`；40004 超 512 `core/core.py:226-227,275-276`（均 `raise ValueError(code)`）；40005 NaN/无穷（含 fsum 对 +/-inf 抛错）`core/core.py:127-134`；40006 绝对值超阈 `core/core.py:141-151`；编号落桶 `skip_codes[code-40001]` 与整帧丢弃 `core/core.py:155-167` | `check.py:239-275`（六类致命 × 整块/逐字节；四类跳过 × 整块/逐字节 + 编号断言；跳过后续算 2.5）；`check.py:323-350` 并发后复算 | `python check.py` → `OK lossacc`；追加实测：NaN 跳过后续流返回 `frames=2 skipped=1 skip_codes=[0,0,0,0,1,0] sum=2.5`；16 线程 96 次校验 `ALL OK` |

## 验收命令与原始输出

```bash
cd q25_lossacc && python check.py     # 验收（功能 + 精度 + 资源 + 边界 + 性能 + 稳定性）
```

最后一次完整运行（退出码 0）的原始 stdout：

```
case=mix bytes=2052 frames=48 values=816 staging=0 ms=0.135 sum=42.255239123478532
case=half bytes=2640 frames=20 values=1280 staging=0 ms=0.066 sum=36.009051322937012
case=single bytes=5240 frames=20 values=1280 staging=0 ms=0.058 sum=36.020559950615279
case=int8 bytes=2620 frames=20 values=2560 staging=0 ms=0.157 sum=-32.2421875
case=zero bytes=2317 frames=3 values=704 staging=0 ms=0.030 sum=0
case=cancel bytes=68 frames=4 values=14 staging=0 ms=0.009 sum=10.0078125
case=subnormal bytes=38 frames=3 values=9 staging=0 ms=0.006 sum=2.384185791015625e-07
bulk bytes=37513 values=16384 values_per_s=22928025
done
OK lossacc
```

`python bench.py` 单独运行的关键行：

```
bulk bytes=37513 values=16384 values_per_s=23570238
done
```

补充对抗验证（临时脚本，不在仓库内；对 `check.exact` 与 `witness.accumulate`
双参照、951 个语料组 × 多种切分/喂入方式/随机畸形）：

```
TOTAL cmp groups: 951
max relative float diff vs exact: 7.545e-16 ; fields where g!=e bitwise: 70
FUZZ ALL PASS
```

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。（实现仅用 `math`、`struct`、
  `threading`、函数内惰性导入的 `fractions`，全部标准库。）
- 验收命令：`cd q25_lossacc && python check.py`（桩必须失败、参考实现必须通过）。
  原始桩 `accumulate` 抛 `NotImplementedError`，替换后本实现连续多轮运行均 `OK lossacc`。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
