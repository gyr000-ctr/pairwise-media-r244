use std::time::Instant;

use q25_colmax::{baseline, fnv1a, measure, scan, ColStat, Report};

fn xorshift(state: &mut u64) -> u64 {
    let mut x = *state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    *state = x;
    x
}

fn column(kind: u8, name: &str, values: &[f64]) -> Vec<u8> {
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
        8 => {
            for v in values {
                body.extend_from_slice(&v.to_le_bytes());
            }
        }
        _ => {
            for v in values {
                body.extend_from_slice(&(*v as i32).to_le_bytes());
            }
        }
    }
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

fn vals(n: usize, seed: u64, scale: f64) -> Vec<f64> {
    let mut st = seed | 1;
    let mut out = Vec::with_capacity(n);
    for _ in 0..n {
        let x = (xorshift(&mut st) % 2001) as f64 - 1000.0;
        out.push(x * scale);
    }
    out
}

fn main() {
    let rows = 262_144usize;
    let d = block(
        rows as u32,
        vec![column(4, "loss", &vals(rows, 17, 10.0)),
             column(2, "grad", &vals(rows, 19, 3.0))],
    );
    let mut want = vec![ColStat::EMPTY; 2];
    let t0 = Instant::now();
    let base = baseline(&d, &mut want).unwrap();
    let tb = t0.elapsed().as_secs_f64();

    let mut buf = vec![ColStat::EMPTY; 2];
    let mut tn = f64::INFINITY;
    let mut peak = 0usize;
    let mut allocs = 0u64;
    let mut rep = Report { rows: 0, cols: 0, skipped: 0, total: 0.0, min: 0.0, max: 0.0 };
    for _ in 0..3 {
        let t0 = Instant::now();
        let (r, mem) = measure(|| scan(&d, &mut buf).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
        peak = mem.peak;
        allocs = mem.allocs;
        rep = r;
    }
    println!(
        "colmax bytes={} rows={} cols={} base_ms={:.3} scan_ms={:.3} Mrow_per_s={:.3}",
        d.len(),
        rows,
        rep.cols,
        tb * 1e3,
        tn * 1e3,
        (rows as f64 / tn) / 1e6
    );
    println!(
        "colmax ratio={:.2}x peak_extra={} B allocs={} total={:.17e} base_total={:.17e}",
        tb / tn.max(1e-9),
        peak,
        allocs,
        rep.total,
        base.total
    );
}
