"""Reproduce the empty-mask memory figure quoted in the README and demo.

The shipped `compare_components` returns before touching a full-resolution
label map when a mask is empty. The `--baseline` mode measures the pre-fix
shape (two int32 label maps plus one int64 pair map and its sort) so the two
numbers can be compared with the same interpreter and the same tracemalloc
instrumentation.
"""
import argparse
import tracemalloc

import numpy as np
from scipy import ndimage

from maskledger.components import compare_components


def measure_fast_path(size):
    reference = np.zeros((size, size), dtype=bool)
    candidate = np.zeros_like(reference)
    tracemalloc.start()
    try:
        result = compare_components(reference, candidate)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak, result


def measure_baseline(size):
    reference = np.zeros((size, size), dtype=bool)
    candidate = np.zeros_like(reference)
    tracemalloc.start()
    try:
        ref_labels, _ = ndimage.label(reference, structure=np.ones((3, 3), bool))
        cand_labels, count = ndimage.label(candidate, structure=np.ones((3, 3), bool))
        pairs = ref_labels.astype(np.int64) * (count + 1) + cand_labels
        np.unique(pairs, return_counts=True)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak


def human(count):
    return f'{count} B' if count < 1024 else f'{count / 1024 / 1024:.1f} MiB'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--size', type=int, default=4096)
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    peak, result = measure_fast_path(args.size)
    print(f'empty {args.size}x{args.size} masks, fast path: {human(peak)} peak')
    print(f'result: {result}')
    if args.baseline:
        print(f'pre-fix full-resolution path: {human(measure_baseline(args.size))} peak')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
