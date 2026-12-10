
import time

import cases
import core


def main():
    for case in ("ints", "floats", "unary", "nested", "shapes", "mixed"):
        raw, cnt = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.parse(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d stmts=%d skipped=%d staging=%d ms=%.3f depth=%d sum=%.17g"
              % (case, len(raw), st["stmts"], got["skipped"], st["staging"], dt,
                 got["max_depth"], got["value_sum"]))
    raw, cnt = cases.stream("bulk", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.parse(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        rate = len(raw) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk bytes=%d stmts=%d bytes_per_s=%.0f" % (len(raw), cnt, best))
    print("done")


if __name__ == "__main__":
    main()
