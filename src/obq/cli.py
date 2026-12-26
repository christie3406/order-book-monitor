"""Command line: `obq all`, or a single stage."""
import argparse
import time

from . import pipeline


def main() -> None:
    p = argparse.ArgumentParser(prog="obq", description=__doc__)
    p.add_argument("stage", choices=["extract", "books", "load", "report", "all"])
    stage = p.parse_args().stage

    def report():
        from .report import build
        build()

    steps = {"extract": pipeline.run_extract, "books": pipeline.run_books,
             "load": pipeline.run_load, "report": report}
    for name, fn in steps.items():
        if stage in (name, "all"):
            t = time.time()
            fn()
            print(f"[{name}] {time.time() - t:.0f}s")


if __name__ == "__main__":
    main()
