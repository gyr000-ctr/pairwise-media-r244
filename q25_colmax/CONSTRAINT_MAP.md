# 约束核对表：q25_colmax

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试 = 约束未完成；改动检查脚本或测试即视为约束未完成。**

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 单列 / 多列 / 四种取值宽度混排 / 含跳过列的结果与现状实现逐项一致 | `src/lib.rs:346` `scan`；宽度分支 `:395`（f64）、`:444`（整型 i128）；跳过 `:385`；逐列状态在循环体内声明，每列天然复位 | `single_and_multi_column`、`widths_reset_per_column`、`large_and_skewed_columns`、`skip_columns_and_continue` | `cargo test --release --offline`：`test single_and_multi_column ... ok`、`test widths_reset_per_column ... ok`、`test large_and_skewed_columns ... ok`、`test skip_columns_and_continue ... ok` |
| C2 | 同一份块上比现状实现快 20 倍以上 | 同上；无 Vec/format/parse，单遍直读载荷，整型走 i128 整数加法 | `speedup_over_baseline`；`src/bin/bench.rs` | `cargo run --release --offline --bin bench`：`colmax bytes=1572908 rows=262144 cols=2 base_ms=25.217 scan_ms=0.427 Mrow_per_s=613.715`；`colmax ratio=59.04x peak_extra=0 B allocs=0 ...` |
| C3 | 单次调用堆分配次数为 0、分配峰值 0 字节，且不随行数增长 | `scan` 全函数无 `Vec`/`String`/`Box`/`format!`，仅用切片与栈上标量；观测由库内 `Tracker`/`measure`（`src/lib.rs:23-87`）记账 | `zero_heap_allocation`、`size_matrix` | `size_matrix` 原始行：`4KB bytes=5158 rows=1024 rate=463.348 Mrow/s allocs=0 peak=0`、`1MB bytes=1310758 rows=262144 rate=643.975 Mrow/s allocs=0 peak=0`、`4MB bytes=5242918 rows=262144 rate=650.692 Mrow/s allocs=0 peak=0`；`test zero_heap_allocation ... ok` |
| C4 | 整型列合计与 128 位整数精确参照相对误差 ≤1e-12；双精度列病态取值同上 | 整型 `sum128: i128` 精确累加后一次转 f64（`src/lib.rs:444`）；f64 列复用库内 `kahan`（`:186`）按列补偿，块级合计再补偿一次 | `precision_on_pathological_columns`、`golden_reference_block`、`size_matrix` | `test precision_on_pathological_columns ... ok`；`test golden_reference_block ... ok`；bench 行 `total=4.91784200000000000e6 base_total=4.91784200000000000e6`（与 baseline 逐位相同） |
| C5 | 头部过短 / 字段越界 / 长度不符 / 校验值不符 / 输出缓冲过小各返回唯一编号，不 panic | 头部校验复用只读 `header`（`src/lib.rs:167-184`，编号 40001/40002/40004）；长度校验 `:371-383` 与 `:504`（40003）；缓冲校验 `:348-350`（40005） | `error_codes_are_fixed_numbers`（断言 40001..40005 固定编号） | `test error_codes_are_fixed_numbers ... ok` |
| C6 | 未知列类型与非有限取值整列跳过并计数，之后仍可继续 | 未知类型 `src/lib.rs:385-390`（40006 口径，跳过并 `continue`）；NaN/无穷 `:395-432` 检测 `!v.is_finite()`（40007 口径），均写 `ColStat::EMPTY` | `skip_columns_and_continue` | `test skip_columns_and_continue ... ok`（块内 skipped=3、cols=1，跳过后继续解析后续列） |
| C7 | 8 线程并发结果与单线程一致 | `scan` 无可变静态状态，全部状态为调用栈局部变量，`&[u8]` 只读，天然 `Sync` | `concurrent_matches_single`（`std::thread::scope` 8 线程） | `test concurrent_matches_single ... ok` |

补充约束（任务正文，非测试矩阵内断言）：

| 约束 | 代码位置 | 验证方式 | 运行输出（命令 + 原始行） |
|---|---|---|---|
| 零外部依赖、仅标准库、离线构建 | `Cargo.toml` `[dependencies]` 为空 | `cargo build --release --offline` | `Finished release profile [optimized] target(s)`，无任何依赖编译 |
| 三档（4 KB/1 MB/4 MB）逐档吞吐 | `scan` | `cargo test --release --offline -- --nocapture size_matrix` | 463.348 / 643.975 / 650.692 Mrow/s（见 C3 原始行） |
| 规模放大 10 倍每字节耗时涨幅 ≤10% | 同上 | 独立测量工程 `artifacts/scale_harness`（不改动交付 crate 的测试）：`cargo run --release --offline` | `ns/byte 0.3027 -> 0.3031 growth=+0.13% ... allocs=(0,0) peak=(0,0)`；`ns/byte 0.3001 -> 0.3024 growth=+0.76% ... allocs=(0,0) peak=(0,0)`；`scale_check PASS` |
| 两份只读参照一致（golden 块 + baseline） | `scan` | `golden_reference_block` + 全部 `check_block` 用例 | `test golden_reference_block ... ok`，11/11 全绿 |

## 约定

- 只允许使用标准库，不引入第三方 crate，离线构建。
- 验收命令：`cd q25_colmax && cargo test --release --offline -q`。
- 指标只认测试与 `bench` 打印的原始输出，不接受口头结论。
- 最终验收原始结果：`test result: ok. 11 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out`。
