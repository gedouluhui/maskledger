"""Deterministic component records and overlap-based structural events.

IDs are local to one mask comparison, assigned in raster order rather than
using SciPy's implementation-dependent label numbers. Matching is evidence,
not annotation identity: it never changes the auditor's explicit ID contract.
"""
import numpy as np
from scipy import ndimage

from .errors import InputError


def _validate(mask, name):
    if not isinstance(mask, np.ndarray) or mask.dtype != np.bool_ or mask.ndim != 2 or not mask.size:
        raise InputError(f'{name}: expected a nonempty 2D boolean array')


def _region(slice_, origin=(0, 0)):
    y, x = slice_
    return [int(x.start) + origin[0], int(y.start) + origin[1],
            int(x.stop-x.start), int(y.stop-y.start)]


def _holes(component, origin=(0, 0)):
    filled = ndimage.binary_fill_holes(component)
    labels, count = ndimage.label(filled & ~component)  # 4-connected background
    regions = ndimage.find_objects(labels)
    holes = []
    for index, box in enumerate(regions, 1):
        area = int(np.count_nonzero(labels[box] == index))
        if area:
            holes.append({'id': None, 'area': area, 'bbox': _region(box, origin)})
    holes.sort(key=lambda h: (h['bbox'][1], h['bbox'][0], h['bbox'][3], h['bbox'][2]))
    for index, hole in enumerate(holes, 1):
        hole['id'] = f'h{index}'
    return holes


def _label_components(mask):
    if not mask.any():
        return None, [], np.empty(0, dtype=np.int32)
    raw, count = ndimage.label(mask, structure=np.ones((3, 3), bool))
    regions = ndimage.find_objects(raw)
    ordered = []
    for label, box in enumerate(regions, 1):
        local = mask[box] & (raw[box] == label)
        y, x = box[0].start, box[1].start
        first = y * mask.shape[1] + x + int(np.flatnonzero(local.ravel())[0])
        ordered.append((first, label, box, local))
    ordered.sort(key=lambda row: row[0])
    raw_to_canonical = np.zeros(count + 1, dtype=np.int32)
    records = []
    for index, (_, label, box, local) in enumerate(ordered, 1):
        raw_to_canonical[label] = index
        y, x = box[0].start, box[1].start
        records.append({'id': f'c{index}', 'area': int(np.count_nonzero(local)),
                        'bbox': _region(box), 'holes': _holes(local, (x, y))})
    return raw, records, raw_to_canonical


def component_records(mask):
    """Return canonical area/bbox/hole records for 8-connected components."""
    _validate(mask, 'mask')
    return _label_components(mask)[1]


def _event(type_, refs, cands, overlaps, added=0, removed=0):
    return {'type': type_, 'reference_ids': refs, 'candidate_ids': cands,
            'overlaps': overlaps, 'added_pixels': int(added), 'removed_pixels': int(removed)}


def compare_components(reference, candidate):
    """Compare masks with deterministic positive-overlap relations.

    Multiple sources for a candidate are a merge; multiple targets for a
    source are a split. Unmatched components appear/disappear. A one-to-one
    relation persists implicitly. Hole topology is evaluated on the candidate
    union, then each changed region is attributed to the positive-overlap
    candidate that fills it or forms its boundary. This keeps split and
    many-to-many comparisons from crediting a primary candidate for another
    candidate's fill or double-counting a hole that remains enclosed.
    """
    _validate(reference, 'reference')
    _validate(candidate, 'candidate')
    if reference.shape != candidate.shape:
        raise InputError('mask shapes differ')
    ref_labels, ref_records, ref_ids = _label_components(reference)
    cand_labels, cand_records, cand_ids = _label_components(candidate)
    ref_count, cand_count = len(ref_records), len(cand_records)

    edges: list[tuple[int, float, int, int, int]] = []
    if ref_labels is not None and cand_labels is not None:
        both = (ref_labels > 0) & (cand_labels > 0)
        if both.any():
            pairs = (ref_labels[both].astype(np.int64) * (len(cand_ids)) +
                     cand_labels[both])
            unique, counts = np.unique(pairs, return_counts=True)
            for value, pixels in zip(unique, counts, strict=True):
                raw_r, raw_c = divmod(int(value), len(cand_ids))
                if raw_r and raw_c:
                    r, c = int(ref_ids[raw_r]), int(cand_ids[raw_c])
                    iou = int(pixels) / (ref_records[r-1]['area'] + cand_records[c-1]['area'] - int(pixels))
                    edges.append((-int(pixels), -iou, r, c, int(pixels)))
    edges.sort()
    # Keep every positive-overlap edge: enforcing one-to-one matching would
    # erase the very merge/split evidence this API exists to explain.
    matched_refs: dict[int, int] = {}
    matched_cands: dict[int, int] = {}
    overlaps: list[dict] = []
    for _, _, r, c, pixels in edges:
        matched_refs.setdefault(r, c); matched_cands.setdefault(c, r)
        overlaps.append({'reference_id': f'c{r}', 'candidate_id': f'c{c}', 'pixels': pixels})

    ref_sources: dict[str, list[str]] = {}
    for row in overlaps:
        ref_sources.setdefault(row['candidate_id'], []).append(row['reference_id'])
    cand_targets: dict[str, list[str]] = {}
    for row in overlaps:
        cand_targets.setdefault(row['reference_id'], []).append(row['candidate_id'])
    if cand_labels is None:
        added = np.empty(0, dtype=np.float64)
    else:
        added = ndimage.sum(candidate & ~reference, cand_labels, index=range(1, len(cand_ids)))
    if ref_labels is None:
        removed = np.empty(0, dtype=np.float64)
    else:
        removed = ndimage.sum(reference & ~candidate, ref_labels, index=range(1, len(ref_ids)))
    added_by_id = {f'c{int(canonical)}': int(added[raw-1])
                   for raw, canonical in enumerate(cand_ids) if raw}
    removed_by_id = {f'c{int(canonical)}': int(removed[raw-1])
                     for raw, canonical in enumerate(ref_ids) if raw}
    events = []
    for candidate_id in sorted(ref_sources, key=lambda value: int(value[1:])):
        sources = sorted(ref_sources[candidate_id])
        if len(sources) > 1:
            events.append(_event('merge', sources, [candidate_id],
                                 [row for row in overlaps if row['candidate_id'] == candidate_id],
                                 added_by_id[candidate_id]))
    for reference_id in sorted(cand_targets, key=lambda value: int(value[1:])):
        targets = sorted(cand_targets[reference_id])
        if len(targets) > 1:
            events.append(_event('split', [reference_id], targets,
                                 [row for row in overlaps if row['reference_id'] == reference_id],
                                 removed=removed_by_id[reference_id]))
    for r in range(1, ref_count + 1):
        if r not in matched_refs:
            events.append(_event('disappear', [f'c{r}'], [], [], removed=removed_by_id[f'c{r}']))
    for c in range(1, cand_count + 1):
        if c not in matched_cands:
            events.append(_event('appear', [], [f'c{c}'], [], added=added_by_id[f'c{c}']))

    hole_events = []
    has_holes = any(record['holes'] for record in ref_records + cand_records)
    if matched_refs and has_holes:
        after_full = ndimage.binary_fill_holes(candidate) & ~candidate
        ref_raw_by_id = {int(canonical): raw
                         for raw, canonical in enumerate(ref_ids) if raw}
        cand_raw_by_id = {int(canonical): raw
                          for raw, canonical in enumerate(cand_ids) if raw}
        for r in sorted(matched_refs):
            # Edges are sorted by overlap, so the fallback order is deterministic.
            raw_targets = [cand_raw_by_id[int(row[3])] for row in edges if row[2] == r]
            hole_events.extend(_reference_hole_events(
                reference, candidate, ref_labels, cand_labels, after_full,
                ref_raw_by_id[r], r, raw_targets, ref_records[r-1],
                cand_records, cand_ids))
    hole_events.sort(key=lambda e: (0 if e['type'] == 'hole_filled' else 1,
                                   int(e['reference_component_id'][1:]),
                                   e['bbox'][1], e['bbox'][0]))
    return {'reference': ref_records, 'candidate': cand_records, 'events': events,
            'hole_events': hole_events}


def _attribute_candidate(region, candidate_labels, allowed_raw_ids, raw_to_canonical):
    """Choose the candidate that fills or borders one changed-hole region."""
    if candidate_labels is None:
        return allowed_raw_ids[0]
    counts = np.bincount(candidate_labels[region], minlength=len(raw_to_canonical))
    if not any(counts[raw] for raw in allowed_raw_ids):
        adjacent = ndimage.binary_dilation(region, structure=np.ones((3, 3), bool))
        counts = np.bincount(candidate_labels[adjacent], minlength=len(raw_to_canonical))
    return min(allowed_raw_ids,
               key=lambda raw: (-int(counts[raw]), int(raw_to_canonical[raw])))


def _reference_hole_events(reference, candidate, ref_labels, cand_labels,
                           after_full, raw_r, r, raw_targets, ref_record,
                           cand_records, cand_ids):
    """Classify hole changes once, then attribute each region to one candidate."""
    x, y, width, height = ref_record['bbox']
    box = (slice(y, y + height), slice(x, x + width))
    reference_local = reference[box] & (ref_labels[box] == raw_r)
    candidate_local = candidate[box]
    candidate_labels_local = cand_labels[box] if cand_labels is not None else None
    before_full = ndimage.binary_fill_holes(reference_local) & ~reference_local
    after_local = after_full[box]
    filled = before_full & candidate_local
    # Opening either removes foreground to create a new hole, or leaves an
    # old hole's pixels as background while a channel connects it outside.
    opened = ((after_local & ~before_full & reference_local & ~candidate_local) |
              (before_full & ~after_local & ~candidate_local))
    events = []
    for type_, changed, source_kind in [('hole_filled', filled, 'reference'),
                                        ('hole_opened', opened, 'candidate')]:
        labels, _ = ndimage.label(changed, structure=np.ones((3, 3), bool))
        for index, changed_box in enumerate(ndimage.find_objects(labels), 1):
            region = changed[changed_box] & (labels[changed_box] == index)
            if not region.any():
                continue
            raw_c = _attribute_candidate(
                region, candidate_labels_local[changed_box] if candidate_labels_local is not None else None,
                raw_targets, cand_ids)
            c = int(cand_ids[raw_c])
            cy, cx = changed_box[0].start + y, changed_box[1].start + x
            bbox = [cx, cy, changed_box[1].stop - changed_box[1].start,
                    changed_box[0].stop - changed_box[0].start]
            source = ref_record['holes'] if source_kind == 'reference' else cand_records[c-1]['holes']
            hole_id = f'h{index}'
            for hole in source:
                hx, hy, hw, hh = hole['bbox']
                if hx <= cx and hy <= cy and cx + bbox[2] <= hx + hw and cy + bbox[3] <= hy + hh:
                    hole_id = hole['id']
                    break
            events.append({'type': type_, 'id': hole_id, 'area': int(region.sum()),
                           'bbox': bbox, 'reference_component_id': f'c{r}',
                           'candidate_component_id': f'c{c}'})
    return events
