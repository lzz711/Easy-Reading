"""Assemble verbatim evidence inside explicit reading-unit boundaries.

This changes context assembly only: candidate scores/ranking are not confidence,
and surrounding text is not an additional semantic retrieval hit.
"""
import hashlib
from pathlib import Path
from educator.source_spans import line_starts, span_lines


def assemble_evidence(candidates, bounds, top_k=4, budget=8000, margin=350):
    if type(budget) is not int or budget < 1 or not 1 <= top_k <= 100 or margin < 0:
        raise ValueError("无效证据预算")
    sources = {name: Path(name).read_text(encoding="utf-8-sig") for name in bounds}
    groups, used, merged, clipped = [], 0, 0, 0
    for hit in candidates:
        name = hit["source"]
        if name not in bounds:
            continue
        start, end = hit.get("start_char"), hit.get("end_char")
        lo, hi = bounds[name]
        if not (type(start) is int and type(end) is int and
                0 <= lo <= start < end <= hi <= len(sources[name])):
            continue
        overlapping = [g for g in groups if g["source"] == name and
                       start <= g["end_char"] and end >= g["start_char"]]
        if overlapping:
            left = min([start] + [g["start_char"] for g in overlapping])
            right = max([end] + [g["end_char"] for g in overlapping])
            extra = right - left - sum(g["end_char"] - g["start_char"] for g in overlapping)
            if used + extra > budget:
                continue
            first = overlapping[0]
            first.update(start_char=left, end_char=right)
            first["seed_ids"] += [hit["id"]] + [identity for g in overlapping[1:] for identity in g["seed_ids"]]
            for g in overlapping[1:]:
                groups.remove(g)
            used += extra
            merged += 1
        elif len(groups) < top_k:
            remaining = budget - used
            if end - start > remaining:
                # Keep a bounded piece even when a single indexed chunk is huge.
                # Only the first seed may be clipped; later ones cannot displace it.
                if groups or remaining <= 0:
                    continue
                end = start + remaining
                newline = sources[name].rfind("\n", start, end)
                if newline > start:
                    end = newline
                clipped += 1
            groups.append({**hit, "start_char": start, "end_char": end, "seed_ids": [hit["id"]]})
            used += end - start

    seed_chars = used
    # Reserve all selected seeds first. Distribute the remaining budget rather
    # than letting expansion of rank 1 evict evidence from later candidates.
    for i, group in enumerate(groups):
        name = group["source"]
        text, (lo, hi) = sources[name], bounds[name]
        old_start, old_end = group["start_char"], group["end_char"]
        others = [g for g in groups if g is not group and g["source"] == name]
        lo = max([lo] + [g["end_char"] for g in others if g["end_char"] <= old_start])
        hi = min([hi] + [g["start_char"] for g in others if g["start_char"] >= old_end])
        allowance = (budget - used) // (len(groups) - i)
        left_allowance = min(margin, allowance // 2)
        right_allowance = min(margin, allowance - left_allowance)
        start = max(lo, old_start - left_allowance)
        end = min(hi, old_end + right_allowance)
        # Expand to complete lines; seed text itself remains intact.
        if start > lo and text[start - 1:start] != "\n":
            newline = text.find("\n", start, old_start)
            start = newline + 1 if newline >= 0 else old_start
        if end < hi and text[end - 1:end] != "\n":
            newline = text.rfind("\n", old_end, end)
            end = newline + 1 if newline >= old_end else old_end
        used += old_start - start + end - old_end
        group.update(start_char=start, end_char=end)

    output = []
    source_starts = {name: line_starts(text) for name, text in sources.items()}
    for group in groups:
        name, start, end = group["source"], group["start_char"], group["end_char"]
        text = sources[name]
        first_line, last_line = span_lines(source_starts[name], start, end)
        identity = hashlib.sha256(f"chapter-context-v1:{name}:{start}:{end}".encode()).hexdigest()[:20]
        output.append({**group, "id": "ctx-" + identity, "text": text[start:end],
                       "start_line": first_line, "end_line": last_line,
                       "context_assembly": "chapter_v1"})
    return output, {"context_assembly": "chapter_v1", "context_chars": used,
                    "seed_chars": seed_chars, "neighbor_chars": used - seed_chars,
                    "merged_candidates": merged, "clipped_seeds": clipped,
                    "context_budget_chars": budget, "evidence_count": len(output)}
