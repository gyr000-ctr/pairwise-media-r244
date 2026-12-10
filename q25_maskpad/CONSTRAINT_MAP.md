# 约束核对表：q25_maskpad

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试 = 约束未完成；改动检查脚本或测试即视为对应约束未完成。**

实现只改动 `core/core.py`（`core/__init__.py` 的 `from .core import *` 入口不变）；
`check.py` / `cases.py` / `witness.py` / `bench.py` 均未修改。

验收命令（在本目录执行）：

```bash
cd q25_maskpad && python check.py
# 末次完整运行：exit=0，结尾原始行：
#   bulk bytes=39625 valid=14336 valid_per_s=21669173
#   done
#   OK maskpad
```

该命令连续 5 次运行均以 `OK maskpad` 退出（另在 4 核满载扰动下复测性能档仍达标，见 C6）。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 六类掩码形态在整块/逐字节/掩码边界/随机 1000 组切分下六项输出一致 | 流式状态机 `accumulate`（`core/core.py:175-289`）：任意切分按到达顺序拼接，直解路径 `core/core.py:220-242` 与跨片暂存路径 `core/core.py:243-267` 共用 `_parse_header`（`:82-109`）与 `_process_frame`（`:112-172`）；返回八项统计 `:279-288` | `check.py` 一、功能：`for case in ("dense","sparse","half","alt","none","tail","garbage","tiny")` × `whole/byte/edge/random(2,7,1000)`，每个结果同时 `verify` 对 `exact(blob)` 与 `witness.accumulate(parts)`（`check.py:226-235`）；二、tail 每 5 字节两段切点、tiny 全部 (i,j) 三切点（`check.py:242-251`）；七、8 线程 edge 复算（`check.py:344-371`） | `python check.py` → 无 `FAIL`，直达第八节并打印 `OK maskpad`（`/tmp/maskwork/check_final.log`，exit=0）。补充差分：`python /tmp/maskwork/fuzz.py` 对 250 组随机帧形（版本/桶长 1..512/掩码形态/极端取值）× 11 种切分与两份参照比对，`checked comparisons: 2786`，状态机/计数/编号零不一致；`python /tmp/maskwork/stress.py` → `precision comparisons: 1080 bad: 0`、`broad comparisons total: 1632 bad: 0`、`concurrency errors: [] count 0`、`RESULT: ALL STRESS OK` |
| C2 | 被掩掉的位置不计入统计；桶长非整字节时超出桶长的位必须为零 | 掩码按低位在前逐位判定 `core/core.py:161`；超桶位先于置位数校验 `int.from_bytes(...)` 后 `if mask >> bucket: raise 40006`（`:119-122`）；`mask==full_mask` 全有效快路径 `:129-153`，带掩码路径只遍历置位位置；`masked += bucket-valid`（`:171`、`commit :211`）；非整字节桶长（如 bucket=1/7/13/96/101）由 `(bucket+7)>>3` 掩码长度与 `mask >> bucket` 覆盖 | `check.py` 二、`none` 全掩掉断言 `got["n"]==0 and got["masked"]==6*48 and got["sum"]==0.0`（`check.py:238-241`）；`tail` 两段切点扫描与 tiny 全切点（`:242-251`）；四、`40006` 超长位置置位用例 `raw_frame(3,[1.0],keep=[True],bucket=1,extra_mask=[5])`（`check.py:274`）；一、中 `tail`（bucket=101）等非整字节形态 | `python check.py` 全部通过（`OK maskpad`）；`bench.py` 原始行 `case=none bytes=1236 frames=6 valid=0 masked=288 staging=0 ms=0.021 sum=0`；`case=tail bytes=2210 frames=10 valid=170 masked=840 ...`。fuzz 中随机注入超桶位的帧均被计为 40006 跳过且与 `check.exact` 一致 |
| C3 | 1e20 尺度混排、近零抵消与次正规取值与高精度参照相对误差 ≤1e-12 | 解码：v=1 `int8/128.0`（`:137,:164`），v=2/v=4 经 `memoryview.cast("e"/"f")` 零拷贝得到精确 float64 承载（`:126`）；单帧精确舍入求和 `math.fsum(body)`（`:148`）与带掩码生成器 `math.fsum(_kept())`（`:171`）；帧间 Shewchuk 部分和合并 `_add_partial`（`:61-78,:213-214`），终值 `math.fsum(sum_parts/abs_parts)`（`:270-271`）；比较口径与 `check.verify` 相同 `abs(g-e) <= 1e-12*max(abs(e),1e-300)` | `check.py` 三、精度：`scale/cancel/subnormal`（seed=9）× `whole/byte/edge` 走 `both()` 同时对 `exact`（Fraction 全局精确累加后 `float(total)`，`check.py:73-147`）与 `witness.accumulate` 双参照 `verify`（`check.py:253-257`）；六、性能档再对 bulk 做一次数值比对（`check.py:324`） | `python check.py` 无精度 FAIL → `OK maskpad`。补充多种子：`stress.py` 对三场景 seed 0..59 × whole/byte/edge/random 共 1080 次比对 `bad: 0`（含 1e20±1e20 抵消、1e-40 次正规 fp32、fp16 次正规）；bulk 与 witness 数值逐位同量级，专用计时脚本打印 `BULK ... S=-61.766535131726414 A=47504.739633524325`（与 witness 返回值相同） |
| C4 | 掩码为 1 的位置含 NaN/无穷、超出桶长的位被置位各返回唯一编号并计为跳过 | 有限性校验 `if x != x or x == _INF or x == _NINF: raise ValueError(40005)`（`core/core.py:165-167`）；全有效快路径以 `math.isfinite(s)` 与 fsum 的 inf±inf 异常兜底归 40005（`:146-152`）；超桶位 `raise ValueError(40006)`（`:120-122`）；`commit` 捕获 ≥40005 的编号，`skipped += 1` 且 `skip_codes[code-40001] += 1` 后继续（`:198-208`） | `check.py` 四、`skip` 四例（NaN、+inf、-inf 落在 mask=1、40006 超长位），每例分别以整块与逐字节切分喂入，并断言前导好帧 `frames==1/skipped==1` 且编号落位 `skip_codes[code-40001]==1`（`check.py:270-292`）；跳过之后继续的三帧序列断言 `frames==2/skipped==1/sum≈2.5`（`check.py:293-297`） | `python check.py` 通过（`OK maskpad`）。`bench.py` 的 `garbage` 语料（被掩位置含 nan/inf/-inf/1e38 残留字节）正常出数：`case=garbage bytes=1201 frames=8 valid=256 masked=256 ... sum=22.728381074965`；fuzz 中 4 类跳过嵌入好帧序列的结果与 `check.exact` 完全一致 |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值与暂存峰值 ≤4 KB，暂存只留当前一帧并复用 | 暂存区 `stage = bytearray()` 按需增长、帧提交后 `stage.clear()` 原地复用（`core/core.py:193,:267`）；跨片前缀经 `bytearray(memoryview(chunk)[...])` 直接拷贝、无整段输入复制（`:227,:235,:257`）；完整帧全部在输入缓冲上偏移解析（`:126`），不缓存帧/取值列表；遥测 `_STATS["staging"]` 记录暂存高水位（`:28,:276-277`），`stats()/reset_stats()` 见 `:50-58` | `check.py` 五、资源三档 `peak_of(lambda: core.accumulate([blob]))`（tracemalloc 峰值）断言 `peak <= 4096`、`stats()["staging"] <= 4096`、`bytes==len(blob)`、`frames==got["frames"]`（`check.py:301-316`） | 用 `check.peak_of` 同协议实测（`cases.stream(case,5)[0][:limit]`）：`4KB peak=2100 staging=0 bytes=2520 frames=12`（sparse seed5 全流仅 2520B、12 整帧，无跨片暂存）；`1MB peak=2581 staging=1296 bytes=1048576 frames=494`；`4MB peak=2229 staging=944 bytes=4194304 frames=1978`；三者均 ≤4096。`python check.py` 第五节通过（否则会在 `FAIL ... 内存峰值` 处 exit，无法到达 `OK maskpad`）。初版固定 2120B 暂存曾测得 4133/5751/5047 超限，改为动态复用暂存后达标 |
| C6 | 吞吐 ≥ 只读参照 20 倍；规模放大 10 倍每字节耗时涨幅 ≤10%；8 线程并发一致 | 热路径零 Python 逐值掩码遍历：全有效帧用 `memoryview.cast` + C 版 `math.fsum`/`map(abs,...)`（`core/core.py:126-153`）；仅带掩码帧走生成器（`:160-171`）；状态机单遍线性、无二次消费；`accumulate` 无调用级可变状态，仅 `_STATS` 遥测自增（`:274-277`） | `check.py` 六、`best_pair` 交错计时 reps=5 取最小值，`ratio=tb/tn >= 20`（`check.py:319-328`）；`per_unit_pair` 对 `head(mid,8)`=16960B 与 `head(mid,80)`=169600B 交错 reps=11，断言 `t_big <= 1.1*t_small`（`check.py:329-342`）；七、8 线程 Barrier 并发各跑 2 轮 edge 切分并 `verify`（`check.py:344-371`） | 同协议实测：`BULK witness_best=20.541 ms core_best=0.686 ms ratio=29.93x (gate>=20)`；4 核 CPU 满载扰动下 `ratio=31.18x`。规模档：`small bytes=16960 per-byte=4.955 ns ; big bytes=169600 per-byte=4.911 ns ; rise=-0.90% (gate<=10%)`。`python bench.py` 原始行 `bulk bytes=39625 valid=14336 valid_per_s=21524748`（另一次 21669173 / 20539122）。`check.py` 第七节 8 线程通过并打印 `OK maskpad`；`stress.py` 16 线程 ×4 轮 `concurrency errors: [] count 0` |
| C7 | 畸形逐类唯一编号，跳过型继续 / 致命型终止，之后入口仍可继续 | 致命编号在帧头解析处直接抛出（40001 `:91`、40002 `:98`、40004 `:101`、40003 `:104`）与帧处理处（40003 `:124`），不被 `commit` 吞掉：`code < 40005` 一律 `raise`（`core/core.py:202-205`）；跳过编号在 `commit` 内计数后返回，状态机继续下一帧（`:206-208`）；所有局部状态均为 `accumulate` 栈上变量，异常后下次调用全新开始 | `check.py` 四、7 个致命用例（40001×2、40002×2、40003、40004×2）各以整块与逐字节切分断言 `ValueError.args[0]==code`（`check.py:261-285`）；4 个跳过用例断言计数与编号（`:286-292`）；致命/跳过之后的新调用 `ok = core.accumulate([...])` 断言两帧有效、一帧跳过、`sum≈2.5`（`:293-297`）；截断前缀 `good[:cut]` 对 5 个切点比对 `exact(good[:cut])`（`:298-299`） | `python check.py` 全部通过 → `OK maskpad`（连续 5 次）。fuzz `run_malformed_codes` 对 7 个致命 blob × whole/byte/random 三种切分全部得到相同编号，4 类跳过嵌入流与 `check.exact` 计数一致；`fuzz.py` 输出 `checked comparisons: 2786` 中畸形路径无失败 |

## 约定

- 只允许使用 Python 标准库；本实现仅 `import math`（`memoryview`/`bytearray` 为内置类型），无第三方依赖。
- 验收命令：`cd q25_maskpad && python check.py`（桩必须失败、参考实现必须通过；当前交付实现已通过，输出 `OK maskpad`，exit=0）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
- 未改动 `check.py`、`cases.py`、`witness.py`、`bench.py`、`core/__init__.py`；唯一源码改动为 `core/core.py`（原 `NotImplementedError` 桩替换为完整实现，并保留 `reset_stats/stats/accumulate` 签名与 `_STATS` 遥测约定）。
