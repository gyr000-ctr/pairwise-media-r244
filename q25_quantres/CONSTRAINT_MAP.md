# 约束核对表：q25_quantres

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试 = 约束未完成；改动检查脚本或测试即视为对应约束未完成。**

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 六个形态在 16/64/256/1024/4096 五档分辨率下九项输出逐位相同 | `core/core.py:157-158`（resolution 只做合法性校验，不参与计算）；聚合按取值下标入表 `core/core.py:88`；分位/top 由聚合表单遍升序扫描得出 `core/core.py:121-134` | `check.py` 第一节（171-184 行，8 形态 × 5 分辨率，对 witness 与逐键重算双重比对 + 同形态跨分辨率 `got != base` 断言） | `python3 check.py` → `OK quantres`；另跑 400 组随机流×5 分辨率 → `fuzz OK: 400 trials x 5 resolutions, bit-identical to witness and exact recompute` |
| C2 | 整块/逐条/随机八段/洗牌四种注入粒度下结果与逐键重算一致 | 聚合只认“取值 -> 权重和”，与到达顺序无关：`core/core.py:88`（`table[k] = table[k] + wt`，同键累加可交换） | `check.py` 第二节（186-193 行，whole/single/random2/random8/shuffle 对 `exact()` 逐项 `verify`） | `python3 check.py` → `OK quantres`（第二节无 FAIL 即四种粒度全部一致） |
| C3 | 加权均值与高精度参照相对误差 ≤1e-12（权重悬殊、全同取值、满刻度表） | 整数精确累计 `sx += k*wt`、`w_total += wt`（`core/core.py:90-91`），收尾一次双精度除法 `sx / w_total`（`core/core.py:146`），与 `float(Fraction(sx,w_total))` 同为正确舍入 double | `check.py` 第三节（195-198 行 heavy/same/wide 走 `both()`，容差断言在 127 行 `REL=1e-12`） | `python3 check.py` → `OK quantres`；独立加测：`skew mean ... rel_err=0.000e+00`、`full-scale mean rel_err=0.000e+00, quantiles (2047, 3721, 4073)` |
| C4 | 分辨率不受支持与条数超限各返回唯一编号；三类跳过型丢弃计数后继续 | 40001 `core/core.py:157-158`；40002 `core/core.py:86-87`；40003 `core/core.py:76-79`；40004 `core/core.py:81-84`；40005 `core/core.py:69-74`（`ValueError(40001/40002)`，跳过型只计数 `continue`） | `check.py` 第四节（199-241 行：致命型捕获 `ValueError` 且 `e.args[0]==code`；跳过型校验 n/skipped/skip_codes 落位/后续结果） | `python3 check.py` → `OK quantres`；独立边界测试 → `40002 boundary OK; post-fatal reuse OK; skips excluded from limit (matches witness)`、`40001 OK (incl. non-int resolutions)` |
| C5 | 1048576 条取样下单次调用新增内存峰值 ≤4 KB，统计表新增分配 0 次 | 统计表模块加载期一次性分配 4096 格定长 `array('q')`：`core/core.py:38`；调用路径只读写既有格子，无任何新建表（`alloc` 恒 0）；正常路径扫描即清零 `core/core.py:123`，异常路径回滚清零 `core/core.py:163-170` | `check.py` 第五节（243-251 行，tracemalloc 测 512/131072/1048576 三档峰值 ≤4096 B，并断言 `stats()['alloc']==0`） | `python3 check.py` → `OK quantres`；独立测量：`scale=4KB n=512 peak=3392 B`、`scale=1MB n=131072 peak=3392 B`、`scale=4MB n=1048576 peak=3396 B (limit 4096)`；100 次调用后 `{'calls': 100, 'alloc': 0, 'rows': 1000000}` |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每条耗时上升 ≤10%；50 轮不退化，8 线程并发一致 | 定长数组 O(n+4096) 单遍聚合 + 单遍收尾，无排序/无堆分配；并发由模块级锁串行化复用表 `core/core.py:40,160` | `check.py` 第六节（253-274 行，与 witness 交错计时比 20 倍、4096→40960 每条耗时比 1.10）；第七节（276-312 行，50 轮逐轮 `verify`、8 线程 Barrier 并发对拍） | `python3 check.py` → `OK quantres`；`python3 bench.py` → `bulk rows=16384 rows_per_s=8779338`；独立计时：`witness 56.489 ms, core 1.910 ms, speedup 29.6x`、`per-record small=342.4 ns big=300.4 ns growth=-12.25%`、`50 rounds identical; mean 0.402 ms max 0.747 ms`、`8-thread x5 rounds: consistent` |
| C7 | 畸形逐类唯一编号，跳过型继续 / 致命型终止，之后入口仍可继续 | 五类编号互斥且短路顺序与 witness 一致（`core/core.py:69-87`）；致命型抛出前在外层统一回滚统计表 `core/core.py:163-170`，保证下一次调用读到全零表 | `check.py` 第四节末尾 241 行“坏输入之后复算”；第五节资源测试紧随致命型用例之后；第七节并发后复算 311-312 行 | `python3 check.py` → `OK quantres`；独立测试：40002 抛出后 `post-fatal reuse OK`，并发结束后 `post-concurrency table clean OK` |

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。
- 验收命令：`cd q25_quantres && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
- 本次实现仅改动 `core/core.py`；`check.py`、`cases.py`、`bench.py`、`witness.py` 未做任何修改（`git status` 仅显示 `core/core.py` 一处受控改动）。
