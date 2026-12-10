//! 列式批的求和与最值：现状实现与待提速的高频调用段入口。
//!
//! 块布局：24 字节头（列数 u32 LE、标志 u32 LE、行数 u32 LE、保留字段 u32 LE、
//! 覆盖前 16 字节的 FNV-1a 64 校验值 8 字节 LE），随后逐列：
//! [类型 u8][列名长度 u8][列名][载荷字节数 u32 LE][载荷]。
//! 类型 1/2/4 是 1/2/4 字节有符号小端整数，类型 8 是 8 字节小端双精度；
//! 整型列的载荷字节数必须等于行数乘类型宽度，类型 8 必须是行数乘 8。
//! 其它类型按声明长度整列跳过并计数；类型 8 的列若含 NaN 或无穷也整列跳过。

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

// ---- 堆分配观测：记录本线程的新增峰值与分配次数 ----

thread_local! {
    static LIVE: Cell<isize> = const { Cell::new(0) };
    static PEAK: Cell<isize> = const { Cell::new(0) };
    static ALLOCS: Cell<u64> = const { Cell::new(0) };
}

pub struct Tracker;

unsafe impl GlobalAlloc for Tracker {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let p = System.alloc(layout);
        if !p.is_null() {
            count();
            bump(layout.size() as isize);
        }
        p
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout);
        shrink(layout.size() as isize);
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        let p = System.realloc(ptr, layout, new_size);
        if !p.is_null() {
            count();
            bump(new_size as isize - layout.size() as isize);
        }
        p
    }
}

fn count() {
    let _ = ALLOCS.try_with(|c| c.set(c.get() + 1));
}

fn bump(d: isize) {
    let _ = LIVE.try_with(|live| {
        let n = live.get() + d;
        live.set(n);
        let _ = PEAK.try_with(|peak| {
            if n > peak.get() {
                peak.set(n);
            }
        });
    });
}

fn shrink(d: isize) {
    let _ = LIVE.try_with(|live| live.set(live.get() - d));
}

#[global_allocator]
static GLOBAL: Tracker = Tracker;

/// 一次调用的分配记账。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Mem {
    pub peak: usize,
    pub allocs: u64,
}

/// 在闭包执行期间记录本线程的新增分配峰值与分配次数。
pub fn measure<R>(f: impl FnOnce() -> R) -> (R, Mem) {
    let base = LIVE.with(|c| c.get());
    PEAK.with(|p| p.set(base));
    ALLOCS.with(|c| c.set(0));
    let r = f();
    let peak = PEAK.with(|p| p.get());
    let allocs = ALLOCS.with(|c| c.get());
    (r, Mem { peak: (peak - base).max(0) as usize, allocs })
}

pub const MAX_COLS: u32 = 4096;
pub const MAX_ROWS: u32 = 1_048_576;
pub const MAX_NAME: usize = 64;

// ---- 错误码 ----

#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    /// 头部不足 24 字节。
    HeaderTooShort = 40001,
    /// 列数不在 1..=4096、行数不在 1..=1048576，或标志与保留字段非零。
    HeaderFieldInvalid = 40002,
    /// 列内声明长度与行数不符、整块字节数与声明不符、列名长度超过 64。
    LengthMismatch = 40003,
    /// 头部校验值与前 16 字节不符。
    ChecksumMismatch = 40004,
    /// 输出缓冲小于列数。
    OutBufferTooSmall = 40005,
    /// 未知列类型：该列按声明长度跳过并计数，本编号不入 Err。
    UnknownKind = 40006,
    /// 双精度列含 NaN 或无穷：该列整列跳过并计数，本编号不入 Err。
    NonFiniteColumn = 40007,
}

/// 单列统计：类型、取值个数、合计、最小、最大。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ColStat {
    pub kind: u8,
    pub count: u64,
    pub sum: f64,
    pub min: f64,
    pub max: f64,
}

impl ColStat {
    pub const EMPTY: ColStat =
        ColStat { kind: 0, count: 0, sum: 0.0, min: f64::INFINITY, max: f64::NEG_INFINITY };
}

impl Default for ColStat {
    fn default() -> ColStat {
        ColStat::EMPTY
    }
}

/// 整块汇总：行数、已收列数、被跳过列数、全部取值合计、全局最小与最大。
/// 没有任何有效列时 min 取正无穷、max 取负无穷、total 取 0.0。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Report {
    pub rows: u32,
    pub cols: u32,
    pub skipped: u32,
    pub total: f64,
    pub min: f64,
    pub max: f64,
}

/// 覆盖给定字节的 FNV-1a 64 校验值。
pub fn fnv1a(bytes: &[u8]) -> u64 {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for &b in bytes {
        h ^= b as u64;
        h = h.wrapping_mul(0x0000_0100_0000_01b3);
    }
    h
}

fn width_of(kind: u8) -> usize {
    match kind {
        1 => 1,
        2 => 2,
        4 => 4,
        8 => 8,
        _ => 0,
    }
}

fn header(data: &[u8]) -> Result<(u32, u32), Code> {
    if data.len() < 24 {
        return Err(Code::HeaderTooShort);
    }
    let ncols = u32::from_le_bytes([data[0], data[1], data[2], data[3]]);
    let flags = u32::from_le_bytes([data[4], data[5], data[6], data[7]]);
    let rows = u32::from_le_bytes([data[8], data[9], data[10], data[11]]);
    let resv = u32::from_le_bytes([data[12], data[13], data[14], data[15]]);
    let mut b = [0u8; 8];
    b.copy_from_slice(&data[16..24]);
    if fnv1a(&data[..16]) != u64::from_le_bytes(b) {
        return Err(Code::ChecksumMismatch);
    }
    if ncols == 0 || ncols > MAX_COLS || rows == 0 || rows > MAX_ROWS || flags != 0 || resv != 0 {
        return Err(Code::HeaderFieldInvalid);
    }
    Ok((ncols, rows))
}

fn kahan(acc: &mut f64, comp: &mut f64, x: f64) {
    let t = *acc + x;
    if acc.abs() >= x.abs() {
        *comp += (*acc - t) + x;
    } else {
        *comp += (x - t) + *acc;
    }
    *acc = t;
}

struct Col<'a> {
    kind: u8,
    body: &'a [u8],
}

fn walk<'a>(data: &'a [u8], ncols: u32, mut pos: usize,
            mut visit: impl FnMut(usize, Col<'a>, u32) -> Result<(), Code>) -> Result<usize, Code> {
    for idx in 0..ncols as usize {
        if pos + 2 > data.len() {
            return Err(Code::LengthMismatch);
        }
        let kind = data[pos];
        let nlen = data[pos + 1] as usize;
        pos += 2;
        if nlen > MAX_NAME || pos + nlen + 4 > data.len() {
            return Err(Code::LengthMismatch);
        }
        pos += nlen;
        let len = u32::from_le_bytes([data[pos], data[pos + 1], data[pos + 2], data[pos + 3]]);
        pos += 4;
        let len = len as usize;
        if pos + len > data.len() {
            return Err(Code::LengthMismatch);
        }
        visit(idx, Col { kind, body: &data[pos..pos + len] }, len as u32)?;
        pos += len;
    }
    Ok(pos)
}

/// 现状实现：整列展开成逐值表，再逐元素经十进制文本归一化后补偿累加。
pub fn baseline(data: &[u8], out: &mut [ColStat]) -> Result<Report, Code> {
    let (ncols, rows) = header(data)?;
    if out.len() < ncols as usize {
        return Err(Code::OutBufferTooSmall);
    }
    let mut total = 0.0f64;
    let mut comp = 0.0f64;
    let mut gmin = f64::INFINITY;
    let mut gmax = f64::NEG_INFINITY;
    let mut cols = 0u32;
    let mut skipped = 0u32;
    let rows_n = rows as usize;
    let end = walk(data, ncols, 24, |idx, col, len| {
        let w = width_of(col.kind);
        if w == 0 {
            skipped += 1;
            out[idx] = ColStat::EMPTY;
            return Ok(());
        }
        if len as usize != rows_n * w {
            return Err(Code::LengthMismatch);
        }
        let mut vals: Vec<f64> = Vec::with_capacity(rows_n);
        let body = col.body;
        match col.kind {
            1 => {
                for &b in body {
                    vals.push((b as i8) as f64);
                }
            }
            2 => {
                let mut i = 0;
                while i + 2 <= body.len() {
                    vals.push(i16::from_le_bytes([body[i], body[i + 1]]) as f64);
                    i += 2;
                }
            }
            4 => {
                let mut i = 0;
                while i + 4 <= body.len() {
                    vals.push(i32::from_le_bytes([body[i], body[i + 1], body[i + 2], body[i + 3]])
                        as f64);
                    i += 4;
                }
            }
            _ => {
                let mut i = 0;
                while i + 8 <= body.len() {
                    let mut b = [0u8; 8];
                    b.copy_from_slice(&body[i..i + 8]);
                    vals.push(f64::from_le_bytes(b));
                    i += 8;
                }
            }
        }
        let mut norm: Vec<f64> = Vec::with_capacity(vals.len());
        for v in vals.iter() {
            let text = format!("{}", v);
            norm.push(text.parse::<f64>().unwrap_or(*v));
        }
        let mut s = 0.0f64;
        let mut c = 0.0f64;
        let mut mn = f64::INFINITY;
        let mut mx = f64::NEG_INFINITY;
        let mut bad = false;
        for &v in norm.iter() {
            if !v.is_finite() {
                bad = true;
                break;
            }
            kahan(&mut s, &mut c, v);
            if v < mn {
                mn = v;
            }
            if v > mx {
                mx = v;
            }
        }
        if bad {
            skipped += 1;
            out[idx] = ColStat::EMPTY;
            return Ok(());
        }
        let sum = s + c;
        kahan(&mut total, &mut comp, sum);
        if mn < gmin {
            gmin = mn;
        }
        if mx > gmax {
            gmax = mx;
        }
        out[idx] = ColStat { kind: col.kind, count: rows_n as u64, sum, min: mn, max: mx };
        cols += 1;
        Ok(())
    })?;
    if end != data.len() {
        return Err(Code::LengthMismatch);
    }
    Ok(Report { rows, cols, skipped, total: total + comp, min: gmin, max: gmax })
}

// ---- 待实现 ----

/// 解码一个小端有符号整数并扩展到 i64。
#[inline(always)]
fn load_i16(body: &[u8], i: usize) -> i64 {
    i16::from_le_bytes([body[i], body[i + 1]]) as i64
}
#[inline(always)]
fn load_i32(body: &[u8], i: usize) -> i64 {
    i32::from_le_bytes([body[i], body[i + 1], body[i + 2], body[i + 3]]) as i64
}

/// 返回整块汇总，并把每列统计写进 out（长度必须不小于列数）。
/// 错误码见 Code；未知类型与非有限双精度列按跳过处理，编号只用于计数口径。
///
/// 实现约束：单遍扫描、仅使用栈上状态，不触发任何堆分配；整型列以 i128
/// 精确累加后再转 f64，双精度列按列独立 Kahan 补偿，整块合计同样补偿累加，
/// 因此列合计不随列数漂移。
pub fn scan(data: &[u8], out: &mut [ColStat]) -> Result<Report, Code> {
    let (ncols, rows) = header(data)?;
    if out.len() < ncols as usize {
        return Err(Code::OutBufferTooSmall);
    }
    let n = ncols as usize;
    let rows_n = rows as usize;

    // 整块级状态（只在各列之间延续，列内状态每列重新声明即复位）。
    let mut total = 0.0f64;
    let mut tcomp = 0.0f64;
    let mut gmin = f64::INFINITY;
    let mut gmax = f64::NEG_INFINITY;
    let mut accepted = 0u32;
    let mut skipped = 0u32;

    let mut pos = 24usize;
    for idx in 0..n {
        // 列帧：[类型 u8][列名长度 u8][列名][载荷字节数 u32 LE][载荷]
        if pos + 2 > data.len() {
            return Err(Code::LengthMismatch);
        }
        let kind = data[pos];
        let nlen = data[pos + 1] as usize;
        pos += 2;
        if nlen > MAX_NAME || pos + nlen + 4 > data.len() {
            return Err(Code::LengthMismatch);
        }
        pos += nlen;
        let len = u32::from_le_bytes([data[pos], data[pos + 1], data[pos + 2], data[pos + 3]])
            as usize;
        pos += 4;
        if pos + len > data.len() {
            return Err(Code::LengthMismatch);
        }
        let body = &data[pos..pos + len];
        pos += len;

        let w = width_of(kind);
        if w == 0 {
            // 未知列类型：按声明长度整列跳过（body 已在上面整体跨过）。
            skipped += 1;
            out[idx] = ColStat::EMPTY;
            continue;
        }
        if len != rows_n * w {
            return Err(Code::LengthMismatch);
        }

        if kind == 8 {
            // 双精度列：逐值 Kahan 补偿；遇到 NaN/无穷整列跳过。
            let mut s = 0.0f64;
            let mut c = 0.0f64;
            let mut mn = f64::INFINITY;
            let mut mx = f64::NEG_INFINITY;
            let mut bad = false;
            let mut i = 0;
            while i < len {
                let v = f64::from_le_bytes([
                    body[i],
                    body[i + 1],
                    body[i + 2],
                    body[i + 3],
                    body[i + 4],
                    body[i + 5],
                    body[i + 6],
                    body[i + 7],
                ]);
                if !v.is_finite() {
                    bad = true;
                    break;
                }
                kahan(&mut s, &mut c, v);
                if v < mn {
                    mn = v;
                }
                if v > mx {
                    mx = v;
                }
                i += 8;
            }
            if bad {
                skipped += 1;
                out[idx] = ColStat::EMPTY;
                continue;
            }
            let sum = s + c;
            out[idx] = ColStat { kind, count: rows as u64, sum, min: mn, max: mx };
            kahan(&mut total, &mut tcomp, sum);
            if mn < gmin {
                gmin = mn;
            }
            if mx > gmax {
                gmax = mx;
            }
            accepted += 1;
        } else {
            // 整型列：i128 精确累加，最值在 i64 域维护，最后一次性转 f64。
            let mut sum128: i128 = 0;
            let mut mn = i64::MAX;
            let mut mx = i64::MIN;
            match kind {
                1 => {
                    for &b in body {
                        let v = b as i8 as i64;
                        sum128 += v as i128;
                        if v < mn {
                            mn = v;
                        }
                        if v > mx {
                            mx = v;
                        }
                    }
                }
                2 => {
                    let mut i = 0;
                    while i < len {
                        let v = load_i16(body, i);
                        sum128 += v as i128;
                        if v < mn {
                            mn = v;
                        }
                        if v > mx {
                            mx = v;
                        }
                        i += 2;
                    }
                }
                _ => {
                    let mut i = 0;
                    while i < len {
                        let v = load_i32(body, i);
                        sum128 += v as i128;
                        if v < mn {
                            mn = v;
                        }
                        if v > mx {
                            mx = v;
                        }
                        i += 4;
                    }
                }
            }
            let sum = sum128 as f64;
            let mnf = mn as f64;
            let mxf = mx as f64;
            out[idx] = ColStat { kind, count: rows as u64, sum, min: mnf, max: mxf };
            kahan(&mut total, &mut tcomp, sum);
            if mnf < gmin {
                gmin = mnf;
            }
            if mxf > gmax {
                gmax = mxf;
            }
            accepted += 1;
        }
    }

    if pos != data.len() {
        return Err(Code::LengthMismatch);
    }
    Ok(Report {
        rows,
        cols: accepted,
        skipped,
        total: total + tcomp,
        min: gmin,
        max: gmax,
    })
}
