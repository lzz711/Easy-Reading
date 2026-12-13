"""Line addressing agrees with imported reading units (str.splitlines).

PDF extraction may contain form feeds inside formula glyphs. They must have
the same line meaning in directory ranges, chunk IDs, and displayed citations.
Offsets always address the unchanged normalized source string.
"""
from bisect import bisect_right


def line_starts(text):
    starts = [0]
    for line in text.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return starts


def span_lines(starts, start, end):
    return bisect_right(starts, start), bisect_right(starts, end - 1)
