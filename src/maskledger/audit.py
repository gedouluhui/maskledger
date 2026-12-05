"""One-to-one annotation accounting; identity is declared, not guessed."""
import base64
import io
from collections import Counter
from importlib.metadata import version
from typing import Any

import numpy as np
from PIL import Image

from . import __version__
from .coco import annotation_mask, load_coco, read_json
from .components import compare_components
from .errors import InputError
from .metrics import compare_masks

MAX_PREVIEWS = 80
PREVIEW_MAX_SIDE = 384


def _png(rgb):
    image = Image.fromarray(rgb)
    image.thumbnail((PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE), Image.Resampling.NEAREST)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return base64.b64encode(buffer.getvalue()).decode('ascii')


def _thumbnail_mask(mask):
    """Sample with Pillow's report resizing semantics without creating full RGB."""
    image = Image.fromarray(mask)
    image.thumbnail((PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE), Image.Resampling.NEAREST)
    return np.asarray(image, dtype=bool)


def _previews(a, b):
    sampled_a = _thumbnail_mask(a) if a is not None else None
    sampled_b = _thumbnail_mask(b) if b is not None else None
    if sampled_a is None:
        sampled_a = np.zeros_like(sampled_b)
    if sampled_b is None:
        sampled_b = np.zeros_like(sampled_a)
    results = {}
    for label, mask, color in [('reference', sampled_a, (40,97,205)),
                               ('candidate', sampled_b, (22,135,124))]:
        rgb = np.full((*mask.shape, 3), 242, np.uint8)
        rgb[mask] = color
        results[label] = _png(rgb)
    diff = np.full((*sampled_a.shape, 3), 242, np.uint8)
    diff[sampled_a & sampled_b] = (140,155,177)
    diff[sampled_a & ~sampled_b] = (40,97,205)
    diff[sampled_b & ~sampled_a] = (194,95,35)
    results['difference'] = _png(diff)
    return results


def _pairs(a, b, mapping):
    if mapping is None:
        return [(key, key) for key in sorted(a.keys() & b.keys())], None
    rows, digest = read_json(mapping)
    if not isinstance(rows, list) or len(rows) > 10_000:
        raise InputError('ID map must be a bounded list')
    pairs, used_a, used_b = [], set(), set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'reference_id', 'candidate_id'}:
            raise InputError('ID map entries require reference_id and candidate_id')
        x, y = row['reference_id'], row['candidate_id']
        if type(x) is not int or type(y) is not int or x not in a or y not in b:
            raise InputError('ID map refers to an unknown annotation ID')
        if x in used_a or y in used_b:
            raise InputError('ID map must be one-to-one')
        used_a.add(x); used_b.add(y); pairs.append((x, y))
    return pairs, digest


def audit_coco(reference_path, candidate_path, *, id_map=None, max_pixels=16_777_216,
               component_analysis=False):
    reference = load_coco(reference_path, max_pixels=max_pixels)
    candidate = load_coco(candidate_path, max_pixels=max_pixels)
    aa, bb = reference['annotations'], candidate['annotations']
    if not aa:
        raise InputError('no evidence: reference contains no instances')
    pairs, mapping_digest = _pairs(aa, bb, id_map)
    used_a, used_b = {x for x, _ in pairs}, {y for _, y in pairs}
    pairs += [(x, None) for x in sorted(aa.keys() - used_a)]
    pairs += [(None, y) for y in sorted(bb.keys() - used_b)]
    findings: list[dict[str, Any]] = []
    for x, y in pairs:
        a, b = aa.get(x), bb.get(y)
        im_a: Any = reference['images'][a['image_id']] if a else None
        im_b: Any = candidate['images'][b['image_id']] if b else None
        if a and b and (a['image_id'] != b['image_id'] or
                        (im_a['height'], im_a['width']) != (im_b['height'], im_b['width'])):
            raise InputError(f'annotation {x}->{y}: incompatible image identity/dimensions')
        ma = annotation_mask(a, im_a, max_pixels=max_pixels) if a else None
        mb = annotation_mask(b, im_b, max_pixels=max_pixels) if b else None
        category_a: Any = reference['categories'][a['category_id']] if a else None
        category_b: Any = candidate['categories'][b['category_id']] if b else None
        metrics: Any = compare_masks(ma, mb) if a and b else None
        reasons = []
        if not a: status = 'extra'
        elif not b: status = 'missing'
        else:
            if (category_a['id'], category_a['name']) != (category_b['id'], category_b['name']):
                reasons.append('category_changed')
            if a.get('iscrowd', 0) != b.get('iscrowd', 0): reasons.append('crowd_changed')
            if not metrics['equal']: reasons.append('pixels_changed')
            status = 'changed' if reasons else 'equivalent'
        finding = dict(reference_id=x, candidate_id=y, image_id=(a or b)['image_id'],
                       category_reference_id=category_a['id'] if a else None,
                       category_candidate_id=category_b['id'] if b else None,
                       category_reference=category_a['name'] if a else None,
                       category_candidate=category_b['name'] if b else None,
                       crowd_reference=a.get('iscrowd', 0) if a else None,
                       crowd_candidate=b.get('iscrowd', 0) if b else None,
                       status=status, reasons=reasons, metrics=metrics,
                       previews=_previews(ma, mb) if len(findings) < MAX_PREVIEWS else None)
        findings.append(finding)
        if component_analysis:
            shape = (im_a or im_b)['height'], (im_a or im_b)['width']
            finding['components'] = compare_components(
                ma if ma is not None else np.zeros(shape, dtype=bool),
                mb if mb is not None else np.zeros(shape, dtype=bool))
    summary = dict(Counter(f['status'] for f in findings))
    policy = dict(foreground_connectivity=8, background_connectivity=4,
                  rasterizer=f'pycocotools {version("pycocotools")}',
                  max_pixels=max_pixels, max_previews=MAX_PREVIEWS,
                  preview_max_side=PREVIEW_MAX_SIDE, instance_matching='explicit-map' if id_map is not None else 'annotation-id',
                  scope='Instance pixels, category ID/name, crowd and declared identity. Not image content, bbox, keypoints, source truth or conversion cause.')
    if component_analysis:
        policy.update(component_analysis=True, component_matching='positive-pixel-overlap',
                      component_id_order='raster-order', bbox_format='xywh')
    return dict(schema_version=1, tool_version=__version__,
                status='equivalent' if summary.get('equivalent', 0) == len(findings) else 'changed',
                inputs=dict(reference=reference['input'], candidate=candidate['input'],
                            id_map_sha256=mapping_digest),
                policy=policy, summary=summary, findings=findings)
