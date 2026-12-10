
import time

import cases
import core


def main():
    for case in ("uniform", "bimodal", "tail", "same", "wide", "heavy"):
        rows, keys = cases.items(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.quantiles(iter(rows), 256)
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s rows=%d keys=%d alloc=%d ms=%.3f p50=%d p90=%d p99=%d mean=%.17g"
              % (case, len(rows), keys, st["alloc"], dt, got["p50"], got["p90"],
                 got["p99"], got["mean"]))
    rows, keys = cases.items("bulk", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.quantiles(iter(rows), 1024)
        dt = time.perf_counter() - t0
        rate = len(rows) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk rows=%d rows_per_s=%.0f" % (len(rows), best))
    print("done")


if __name__ == "__main__":
    main()
