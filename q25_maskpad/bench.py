
import time

import cases
import core


def main():
    for case in ("dense", "sparse", "half", "alt", "none", "tail", "garbage"):
        raw, cnt = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.accumulate(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d frames=%d valid=%d masked=%d staging=%d ms=%.3f sum=%.17g"
              % (case, len(raw), st["frames"], got["n"], got["masked"], st["staging"],
                 dt, got["sum"]))
    raw, cnt = cases.stream("bulk", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.accumulate(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        rate = cnt / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk bytes=%d valid=%d valid_per_s=%.0f" % (len(raw), cnt, best))
    print("done")


if __name__ == "__main__":
    main()
