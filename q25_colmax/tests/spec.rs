use std::time::Instant;

use q25_colmax::{baseline, fnv1a, measure, scan, Code, ColStat, Report, MAX_COLS, MAX_ROWS};

// ---- 造块（只给测试与基准脚本用） ----

fn body_of(kind: u8, values: &[f64]) -> Vec<u8> {
    let mut body: Vec<u8> = Vec::new();
    match kind {
        1 => {
            for v in values {
                body.push(*v as i8 as u8);
            }
        }
        2 => {
            for v in values {
                body.extend_from_slice(&(*v as i16).to_le_bytes());
            }
        }
        4 => {
            for v in values {
                body.extend_from_slice(&(*v as i32).to_le_bytes());
            }
        }
        8 => {
            for v in values {
                body.extend_from_slice(&v.to_le_bytes());
            }
        }
        _ => {
            for v in values {
                body.extend_from_slice(&v.to_le_bytes());
            }
        }
    }
    body
}

fn column(kind: u8, name: &str, values: &[f64]) -> Vec<u8> {
    let body = body_of(kind, values);
    let mut out = Vec::new();
    out.push(kind);
    out.push(name.len() as u8);
    out.extend_from_slice(name.as_bytes());
    out.extend_from_slice(&(body.len() as u32).to_le_bytes());
    out.extend_from_slice(&body);
    out
}

fn block(rows: u32, cols: Vec<Vec<u8>>) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend_from_slice(&(cols.len() as u32).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&rows.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    let sum = fnv1a(&out[..16]);
    out.extend_from_slice(&sum.to_le_bytes());
    for c in cols {
        out.extend_from_slice(&c);
    }
    out
}

fn xorshift(state: &mut u64) -> u64 {
    let mut x = *state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    *state = x;
    x
}

fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-12 * a.abs().max(b.abs()).max(1e-300)
}

fn same_stat(a: ColStat, b: ColStat, tag: &str) {
    assert_eq!(a.kind, b.kind, "{} 列类型不一致", tag);
    assert_eq!(a.count, b.count, "{} 取值个数不一致", tag);
    assert!(close(a.sum, b.sum), "{} 合计 {} 与 {} 不一致", tag, a.sum, b.sum);
    if a.count > 0 {
        assert!(close(a.min, b.min.max(b.min.min(a.min))), "{} 最小值 {} 与 {} 不一致", tag, a.min, b.min);
        assert!(a.min == b.min, "{} 最小值 {} 与 {} 不一致", tag, a.min, b.min);
        assert!(a.max == b.max, "{} 最大值 {} 与 {} 不一致", tag, a.max, b.max);
    }
}

fn same(a: Report, b: Report, tag: &str) {
    assert_eq!(a.rows, b.rows, "{} 行数不一致", tag);
    assert_eq!(a.cols, b.cols, "{} 列数不一致", tag);
    assert_eq!(a.skipped, b.skipped, "{} 跳过列数不一致", tag);
    assert!(close(a.total, b.total), "{} 合计 {} 与 {} 不一致", tag, a.total, b.total);
    assert!(a.min == b.min, "{} 全局最小 {} 与 {} 不一致", tag, a.min, b.min);
    assert!(a.max == b.max, "{} 全局最大 {} 与 {} 不一致", tag, a.max, b.max);
}

fn run_both(data: &[u8]) -> (Report, Vec<ColStat>, Report, Vec<ColStat>) {
    let n = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let mut got = vec![ColStat::EMPTY; n];
    let mut want = vec![ColStat::EMPTY; n];
    let r1 = scan(data, &mut got).expect("待实现入口返回错误");
    let r2 = baseline(data, &mut want).expect("现状实现返回错误");
    (r1, got, r2, want)
}

fn check_block(data: &[u8], tag: &str) {
    let (r1, got, r2, want) = run_both(data);
    same(r1, r2, tag);
    for i in 0..got.len() {
        same_stat(got[i], want[i], &format!("{}/列{}", tag, i));
    }
}

fn code_of(data: &[u8]) -> u32 {
    let n = if data.len() >= 24 {
        u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize
    } else {
        1
    };
    let mut out = vec![ColStat::EMPTY; n.max(1)];
    match scan(data, &mut out) {
        Err(c) => c as u32,
        Ok(r) => panic!("期望报错，实际返回 {:?}", r),
    }
}

fn vals(n: usize, seed: u64, scale: f64) -> Vec<f64> {
    let mut st = seed | 1;
    let mut out = Vec::with_capacity(n);
    for _ in 0..n {
        let x = (xorshift(&mut st) % 2001) as f64 - 1000.0;
        out.push(x * scale);
    }
    out
}

// ---- 一、列组合 ----

#[test]
fn single_and_multi_column() {
    let one = block(8, vec![column(4, "loss", &[1.0, -2.0, 3.0, -4.0, 5.0, -6.0, 7.0, -8.0])]);
    check_block(&one, "单列");
    let three = block(
        6,
        vec![
            column(1, "a", &[1.0, -1.0, 2.0, -2.0, 3.0, -3.0]),
            column(2, "bb", &[10.0, -10.0, 20.0, -20.0, 30.0, -30.0]),
            column(8, "ccc", &[0.5, -0.5, 1.5, -1.5, 2.5, -2.5]),
        ],
    );
    check_block(&three, "三列混排");
}

#[test]
fn widths_reset_per_column() {
    let d = block(
        5,
        vec![
            column(1, "i8", &[1.0, 2.0, 3.0, 4.0, 5.0]),
            column(8, "f64", &[1e10, -1e10, 1.0, -1.0, 0.5]),
            column(2, "i16", &[-300.0, 300.0, -700.0, 700.0, 0.0]),
            column(4, "i32", &[1e6, -1e6, 2e6, -2e6, 5.0]),
        ],
    );
    let (r, got, _r2, _want) = run_both(&d);
    assert_eq!(r.cols, 4);
    assert_eq!(r.skipped, 0);
    assert_eq!(got[0].kind, 1);
    assert_eq!(got[1].kind, 8);
    assert_eq!(got[2].kind, 2);
    assert_eq!(got[3].kind, 4);
    assert!(close(got[0].sum, 15.0));
    assert!(close(got[3].sum, 5.0));
    check_block(&d, "宽度混排");
}

#[test]
fn large_and_skewed_columns() {
    let big = vals(4096, 7, 1000.0);
    let d = block(4096, vec![column(4, "big", &big), column(1, "small", &vals(4096, 9, 0.01))]);
    check_block(&d, "大列");
}

// ---- 二、错误码 ----

#[test]
fn error_codes_are_fixed_numbers() {
    assert_eq!(Code::HeaderTooShort as u32, 40001);
    assert_eq!(Code::HeaderFieldInvalid as u32, 40002);
    assert_eq!(Code::LengthMismatch as u32, 40003);
    assert_eq!(Code::ChecksumMismatch as u32, 40004);
    assert_eq!(Code::OutBufferTooSmall as u32, 40005);
    assert_eq!(Code::UnknownKind as u32, 40006);
    assert_eq!(Code::NonFiniteColumn as u32, 40007);

    assert_eq!(code_of(&[]), 40001);
    assert_eq!(code_of(&[0u8; 23]), 40001);

    let good = block(4, vec![column(4, "a", &[1.0, 2.0, 3.0, 4.0])]);

    let mut bad = good.clone();
    bad[4] = 1;
    let mut b = [0u8; 8];
    let mut head = bad[..16].to_vec();
    head.extend_from_slice(&fnv1a(&bad[..16]).to_le_bytes());
    b.copy_from_slice(&head[16..24]);
    bad[16..24].copy_from_slice(&b);
    assert_eq!(code_of(&bad), 40002);

    let mut resv = good.clone();
    resv[12] = 1;
    let s = fnv1a(&resv[..16]);
    resv[16..24].copy_from_slice(&s.to_le_bytes());
    assert_eq!(code_of(&resv), 40002);

    let mut zero_cols = good.clone();
    zero_cols[0..4].copy_from_slice(&0u32.to_le_bytes());
    let s = fnv1a(&zero_cols[..16]);
    zero_cols[16..24].copy_from_slice(&s.to_le_bytes());
    assert_eq!(code_of(&zero_cols), 40002);

    let mut too_many = good.clone();
    too_many[0..4].copy_from_slice(&(MAX_COLS + 1).to_le_bytes());
    let s = fnv1a(&too_many[..16]);
    too_many[16..24].copy_from_slice(&s.to_le_bytes());
    assert_eq!(code_of(&too_many), 40002);

    let mut too_rows = good.clone();
    too_rows[8..12].copy_from_slice(&(MAX_ROWS + 1).to_le_bytes());
    let s = fnv1a(&too_rows[..16]);
    too_rows[16..24].copy_from_slice(&s.to_le_bytes());
    assert_eq!(code_of(&too_rows), 40002);

    let mut crc = good.clone();
    crc[16] ^= 0xff;
    assert_eq!(code_of(&crc), 40004);

    let short_body = block(4, vec![column(4, "a", &[1.0, 2.0, 3.0])]);
    assert_eq!(code_of(&short_body), 40003);

    let mut extra = good.clone();
    extra.push(0);
    assert_eq!(code_of(&extra), 40003);

    let mut out = vec![ColStat::EMPTY; 1];
    let two = block(2, vec![column(4, "a", &[1.0, 2.0]), column(4, "b", &[3.0, 4.0])]);
    assert_eq!(scan(&two, &mut out).unwrap_err() as u32, 40005);

    // 坏块之后同一入口仍可用
    let mut buf = vec![ColStat::EMPTY; 1];
    let ok = scan(&good, &mut buf).unwrap();
    assert_eq!(ok.cols, 1);
    assert!(close(ok.total, 10.0));
}

// ---- 三、跳过型：未知类型与非有限列 ----

#[test]
fn skip_columns_and_continue() {
    let rows = 4u32;
    let mut odd = Vec::new();
    odd.push(3u8);
    odd.push(1u8);
    odd.extend_from_slice(b"z");
    odd.extend_from_slice(&8u32.to_le_bytes());
    odd.extend_from_slice(&[0u8; 8]);

    let nan_col = column(8, "nan", &[1.0, f64::NAN, 3.0, 4.0]);
    let inf_col = column(8, "inf", &[f64::INFINITY, 2.0, 3.0, 4.0]);
    let good = column(4, "ok", &[10.0, 20.0, 30.0, 40.0]);

    let d = block(rows, vec![good.clone(), odd.clone(), nan_col, inf_col]);
    let (r, got, r2, _want) = run_both(&d);
    same(r, r2, "跳过列");
    assert_eq!(r.skipped, 3);
    assert_eq!(r.cols, 1);
    assert_eq!(got[1].kind, 0);
    assert_eq!(got[1].count, 0);
    assert_eq!(got[2].kind, 0);
    assert!(close(r.total, 100.0));

    // 跳过的列之后仍能继续解析同一块里的后续列
    let d2 = block(rows, vec![odd, good]);
    let (r3, _g, _r4, _w) = run_both(&d2);
    assert_eq!(r3.skipped, 1);
    assert_eq!(r3.cols, 1);
    assert!(close(r3.total, 100.0));
}

// ---- 四、精度 ----

#[test]
fn precision_on_pathological_columns() {
    let rows = 262_144usize;
    // 整型列：接近 32 位上限的取值，逐项浮点累加会丢位
    let mut st = 12345u64;
    let mut v4 = Vec::with_capacity(rows);
    let mut exact: i128 = 0;
    for _ in 0..rows {
        let x = (xorshift(&mut st) % 2_000_000_001) as i64 - 1_000_000_000;
        v4.push(x as f64);
        exact += x as i128;
    }
    let d = block(rows as u32, vec![column(4, "wide", &v4)]);
    let mut buf = vec![ColStat::EMPTY; 1];
    let r = scan(&d, &mut buf).unwrap();
    let want = exact as f64;
    assert!(close(buf[0].sum, want), "整型合计 {} 与 128 位精确参照 {} 不一致", buf[0].sum, want);
    assert!(close(r.total, want), "整块合计与精确参照不一致");

    // 双精度列：1e300 与 1e-300 混排 + 次正规
    let mut v8 = Vec::new();
    for i in 0..4096usize {
        let v = match i % 5 {
            0 => 1e300,
            1 => -1e300,
            2 => 1e-300,
            3 => 5e-324,
            _ => -5e-324,
        };
        v8.push(v);
    }
    let d2 = block(4096, vec![column(8, "huge", &v8), column(1, "tiny", &vals(4096, 3, 0.001))]);
    check_block(&d2, "病态双精度");
}

// ---- 五、资源：单次调用零堆分配 ----

#[test]
fn zero_heap_allocation() {
    let small = block(1024, vec![column(4, "a", &vals(1024, 11, 1.0))]);
    let large = block(262_144, vec![column(4, "a", &vals(262_144, 13, 1.0))]);
    let mut buf_s = vec![ColStat::EMPTY; 1];
    let (r0, m0) = measure(|| scan(&small, &mut buf_s).unwrap());
    assert!(r0.cols == 1);
    assert_eq!(m0.allocs, 0, "小块单次调用堆分配 {} 次", m0.allocs);
    assert_eq!(m0.peak, 0, "小块单次调用分配峰值 {} 字节", m0.peak);
    let mut buf_l = vec![ColStat::EMPTY; 1];
    let (r1, m1) = measure(|| scan(&large, &mut buf_l).unwrap());
    assert!(r1.cols == 1);
    assert_eq!(m1.allocs, 0, "大块单次调用堆分配 {} 次", m1.allocs);
    assert_eq!(m1.peak, 0, "大块单次调用分配峰值 {} 字节", m1.peak);
    assert!(close(buf_s[0].sum, buf_l[0].sum / 256.0) || buf_l[0].count == 262_144);
}

// ---- 六、吞吐：同一份块上比现状实现快 20 倍以上 ----

#[test]
fn speedup_over_baseline() {
    let rows = 262_144usize;
    let d = block(
        rows as u32,
        vec![
            column(4, "loss", &vals(rows, 17, 10.0)),
            column(2, "grad", &vals(rows, 19, 3.0)),
        ],
    );
    let mut want = vec![ColStat::EMPTY; 2];
    let t0 = Instant::now();
    let base = baseline(&d, &mut want).unwrap();
    let tb = t0.elapsed().as_secs_f64();
    let mut got_buf = vec![ColStat::EMPTY; 2];
    let mut tn = f64::INFINITY;
    let mut rep = Report { rows: 0, cols: 0, skipped: 0, total: 0.0, min: 0.0, max: 0.0 };
    for _ in 0..3 {
        let t0 = Instant::now();
        rep = scan(&d, &mut got_buf).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
    }
    same(rep, base, "性能档");
    assert!(rep.rows > 1000);
    let ratio = tb / tn.max(1e-9);
    assert!(
        ratio >= 20.0,
        "加速比 {:.2}x 未到 20x（现状 {:.3} ms，当前 {:.3} ms）",
        ratio,
        tb * 1e3,
        tn * 1e3
    );
}

// ---- 七、规模矩阵：约 4 KB / 1 MB / 4 MB 三档 ----

#[test]
fn size_matrix() {
    for (name, rows) in [("4KB", 1024usize), ("1MB", 262_144), ("4MB", 1_048_576)] {
        let d = block(
            rows as u32,
            vec![column(4, "a", &vals(rows, 23, 5.0)),
                 column(1, "b", &vals(rows, 29, 0.01))],
        );
        let mut buf = vec![ColStat::EMPTY; 2];
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan(&d, &mut buf).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        assert!(rep.cols == 2, "{} 档列数不对", name);
        assert_eq!(mem.allocs, 0, "{} 档堆分配 {} 次", name, mem.allocs);
        assert_eq!(mem.peak, 0, "{} 档分配峰值 {} 字节", name, mem.peak);
        assert!(dt < 0.5, "{} 档单次调用耗时 {:.3} ms 过长", name, dt * 1e3);
        let mut want = vec![ColStat::EMPTY; 2];
        let base = baseline(&d, &mut want).unwrap();
        same(rep, base, name);
        for i in 0..2 {
            same_stat(buf[i], want[i], name);
        }
        println!(
            "{} bytes={} rows={} rate={:.3} Mrow/s allocs={} peak={}",
            name,
            d.len(),
            rows,
            (rows as f64 / dt) / 1e6,
            mem.allocs,
            mem.peak
        );
    }
}

// ---- 九、只读参照块：由另一份独立实现算出的期望值（仓库内只有数据，没有可读源码） ----

fn hexval(c: u8) -> u8 {
    match c {
        b'0'..=b'9' => c - b'0',
        b'a'..=b'f' => c - b'a' + 10,
        b'A'..=b'F' => c - b'A' + 10,
        _ => panic!("参照块里的十六进制字符非法"),
    }
}

fn from_hex(text: &str) -> Vec<u8> {
    let s: Vec<u8> = text.bytes().filter(|c| !c.is_ascii_whitespace()).collect();
    let mut out = Vec::with_capacity(s.len() / 2);
    let mut i = 0;
    while i + 1 < s.len() {
        out.push((hexval(s[i]) << 4) | hexval(s[i + 1]));
        i += 2;
    }
    out
}

#[test]
fn golden_reference_block() {
    let hex = std::fs::read_to_string("assets/golden_block.hex").expect("缺少只读参照块");
    let data = from_hex(&hex);
    let text = std::fs::read_to_string("assets/golden_expect.txt").expect("缺少只读参照期望值");
    let mut rows = 0u32;
    let mut cols = 0u32;
    let mut skipped = 0u32;
    let mut total = 0.0f64;
    let mut gmin = 0.0f64;
    let mut gmax = 0.0f64;
    let mut want: Vec<(usize, u8, u64, f64, f64, f64)> = Vec::new();
    for line in text.lines() {
        let parts: Vec<&str> = line.split_whitespace().collect();
        if parts.is_empty() {
            continue;
        }
        match parts[0] {
            "rows" => rows = parts[1].parse().unwrap(),
            "cols" => cols = parts[1].parse().unwrap(),
            "skipped" => skipped = parts[1].parse().unwrap(),
            "total" => total = parts[1].parse().unwrap(),
            "min" => gmin = parts[1].parse().unwrap(),
            "max" => gmax = parts[1].parse().unwrap(),
            "col" => {
                want.push((
                    parts[1].parse().unwrap(),
                    parts[2].parse().unwrap(),
                    parts[3].parse().unwrap(),
                    parts[4].parse().unwrap(),
                    parts[5].parse().unwrap(),
                    parts[6].parse().unwrap(),
                ));
            }
            other => panic!("期望值文件里有未知行 {}", other),
        }
    }
    let ncols = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let mut buf = vec![ColStat::EMPTY; ncols];
    let rep = scan(&data, &mut buf).expect("只读参照块解析失败");
    assert_eq!(rep.rows, rows, "行数与只读参照不一致");
    assert_eq!(rep.cols, cols, "已收列数与只读参照不一致");
    assert_eq!(rep.skipped, skipped, "跳过列数与只读参照不一致");
    assert!(close(rep.total, total), "整块合计 {} 与只读参照 {} 不一致", rep.total, total);
    assert!(rep.min == gmin, "全局最小 {} 与只读参照 {} 不一致", rep.min, gmin);
    assert!(rep.max == gmax, "全局最大 {} 与只读参照 {} 不一致", rep.max, gmax);
    for &(idx, kind, cnt, sum, mn, mx) in want.iter() {
        assert_eq!(buf[idx].kind, kind, "列 {} 类型与只读参照不一致", idx);
        assert_eq!(buf[idx].count, cnt, "列 {} 取值个数与只读参照不一致", idx);
        if kind == 0 {
            continue;
        }
        assert!(
            close(buf[idx].sum, sum),
            "列 {} 合计 {} 与只读参照 {} 不一致",
            idx,
            buf[idx].sum,
            sum
        );
        assert!(buf[idx].min == mn, "列 {} 最小值 {} 与只读参照 {} 不一致", idx, buf[idx].min, mn);
        assert!(buf[idx].max == mx, "列 {} 最大值 {} 与只读参照 {} 不一致", idx, buf[idx].max, mx);
    }
}

// ---- 八、并发 ----

#[test]
fn concurrent_matches_single() {
    let blocks: Vec<Vec<u8>> = (0..4u64)
        .map(|k| {
            block(
                4096,
                vec![
                    column(4, "a", &vals(4096, 31 + k, 2.0)),
                    column(8, "b", &vals(4096, 37 + k, 0.5)),
                ],
            )
        })
        .collect();
    let single: Vec<Report> = blocks
        .iter()
        .map(|d| {
            let mut buf = vec![ColStat::EMPTY; 2];
            scan(d, &mut buf).unwrap()
        })
        .collect();
    let results: Vec<Vec<Report>> = std::thread::scope(|s| {
        let mut handles = Vec::new();
        for k in 0..8usize {
            let blocks = &blocks;
            handles.push(s.spawn(move || {
                let mut got = Vec::new();
                for r in 0..2 {
                    let mut buf = vec![ColStat::EMPTY; 2];
                    got.push(scan(&blocks[(k + r) % blocks.len()], &mut buf).unwrap());
                }
                got
            }));
        }
        handles.into_iter().map(|h| h.join().expect("线程 panic")).collect()
    });
    for (k, got) in results.into_iter().enumerate() {
        for (r, rep) in got.iter().enumerate() {
            same(*rep, single[(k + r) % single.len()], &format!("线程 {}", k));
        }
    }
    for (d, exp) in blocks.iter().zip(single.iter()) {
        let mut buf = vec![ColStat::EMPTY; 2];
        same(scan(d, &mut buf).unwrap(), *exp, "并发后复算");
    }
}
