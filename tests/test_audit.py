import base64
import copy
import gc
import io
import json
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
from pycocotools import mask as coco_mask

from maskledger.audit import _previews, audit_coco
from maskledger.coco import load_coco
from maskledger.errors import InputError
from maskledger.rle import decode_rle


def dataset():
    return {'images': [{'id': 1, 'width': 5, 'height': 3, 'file_name': 'test.png'}],
            'categories': [{'id': 1, 'name': 'shape'}],
            'annotations': [{'id': 7, 'image_id': 1, 'category_id': 1, 'iscrowd': 0,
                             'segmentation': {'size': [3, 5], 'counts': [4, 1, 10]}}]}


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.a = self.root / 'a.json'
        self.b = self.root / 'b.json'
        self.addCleanup(self.tmp.cleanup)

    def write(self, a=None, b=None):
        self.a.write_text(json.dumps(a if a is not None else dataset()), encoding='utf-8')
        self.b.write_text(json.dumps(b if b is not None else dataset()), encoding='utf-8')

    def test_same(self):
        self.write()
        report = audit_coco(self.a, self.b)
        self.assertEqual(report.get('status'), 'equivalent')
        self.assertEqual(report['summary']['equivalent'], 1)
        self.assertNotIn(str(self.root), json.dumps(report))

    def test_reordered(self):
        a = dataset()
        second = copy.deepcopy(a['annotations'][0]); second['id'] = 8
        a['annotations'].append(second)
        b = copy.deepcopy(a); b['annotations'].reverse()
        self.write(a, b)
        self.assertEqual(audit_coco(self.a, self.b).get('status'), 'equivalent')

    def test_missing_and_extra_are_not_automatched(self):
        b = dataset(); b['annotations'][0]['id'] = 8
        self.write(b=b)
        r = audit_coco(self.a, self.b)
        self.assertEqual(r.get('status'), 'changed')
        self.assertEqual(r['summary']['missing'], 1)
        self.assertEqual(r['summary']['extra'], 1)

    def test_explicit_identity_map(self):
        b = dataset(); b['annotations'][0]['id'] = 8
        self.write(b=b)
        mapping = self.root / 'map.json'
        mapping.write_text('[{"reference_id":7,"candidate_id":8}]', encoding='utf-8')
        r = audit_coco(self.a, self.b, id_map=mapping)
        self.assertEqual(r.get('status'), 'equivalent')
        mapping.write_text('[{"reference_id":99,"candidate_id":8}]', encoding='utf-8')
        with self.assertRaises(InputError):
            audit_coco(self.a, self.b, id_map=mapping)

    def test_class_semantics_and_crowd_checked(self):
        for field in ['category', 'crowd']:
            b = dataset()
            if field == 'category': b['categories'][0]['name'] = 'different'
            else: b['annotations'][0]['iscrowd'] = 1
            self.write(b=b)
            self.assertEqual(audit_coco(self.a, self.b).get('status'), 'changed')

    def test_candidate_empty_means_missing(self):
        b = dataset(); b['annotations'] = []
        self.write(b=b)
        self.assertEqual(audit_coco(self.a, self.b).get('status'), 'changed')

    def test_empty_source_is_no_evidence(self):
        a = dataset(); a['annotations'] = []
        self.write(a=a)
        with self.assertRaises(InputError): audit_coco(self.a, self.b)

    def test_known_pixel_difference(self):
        b = dataset(); b['annotations'][0]['segmentation']['counts'] = [5, 1, 9]
        self.write(b=b)
        r = audit_coco(self.a, self.b)
        self.assertEqual(r.get('status'), 'changed')
        self.assertEqual(r['findings'][0]['metrics']['added_pixels'], 1)
        self.assertEqual(r['findings'][0]['metrics']['removed_pixels'], 1)
        self.assertEqual(sum(r['summary'].values()), len(r['findings']))

    def test_coco_polygon_matches_known_bitmap(self):
        a = dataset(); a['images'][0].update(width=4, height=4)
        a['annotations'][0]['segmentation'] = {'size': [4,4], 'counts':[5,2,2,2,5]}
        b = copy.deepcopy(a); b['annotations'][0]['segmentation'] = [[1,1,3,1,3,3,1,3]]
        self.write(a, b)
        self.assertEqual(audit_coco(self.a, self.b).get('status'), 'equivalent')

    def test_invalid_inputs_fail_closed(self):
        cases = []
        a = dataset(); a['annotations'].append(copy.deepcopy(a['annotations'][0])); cases.append(a)
        a = dataset(); a['images'][0]['id'] = True; cases.append(a)
        a = dataset(); a['annotations'][0]['image_id'] = 999; cases.append(a)
        a = dataset(); a['annotations'][0]['category_id'] = 999; cases.append(a)
        a = dataset(); a['annotations'][0]['iscrowd'] = 2; cases.append(a)
        a = dataset(); a['images'][0]['width'] = 100000000; cases.append(a)
        a = dataset(); a['annotations'][0]['segmentation'] = [[0,0,100,0,1,2]]; cases.append(a)
        for a in cases:
            self.write(a=a)
            with self.subTest(a=a), self.assertRaises(InputError): load_coco(self.a)
        self.a.write_text('{"images":[],"images":[]}', encoding='utf-8')
        with self.assertRaises(InputError): load_coco(self.a)

    def test_audit_decodes_each_annotation_side_once_including_unmatched(self):
        a = dataset()
        unmatched_a = copy.deepcopy(a['annotations'][0]); unmatched_a['id'] = 9
        unmatched_a['segmentation']['counts'] = [0, 15]
        a['annotations'].append(unmatched_a)
        b = dataset()
        unmatched_b = copy.deepcopy(b['annotations'][0]); unmatched_b['id'] = 8
        unmatched_b['segmentation']['counts'] = [3, 12]
        b['annotations'].append(unmatched_b)
        self.write(a, b)
        with patch('maskledger.coco.decode_rle', side_effect=decode_rle) as decoder:
            report = audit_coco(self.a, self.b)
        self.assertEqual(decoder.call_count, 4)
        self.assertEqual(report['summary'], {'equivalent': 1, 'missing': 1, 'extra': 1})
        self.assertEqual(report['status'], 'changed')
        self.assertEqual(len(report['findings']), 3)

    def test_load_validates_unmatched_without_allocating_masks(self):
        a = dataset()
        invalid = copy.deepcopy(a['annotations'][0]); invalid['id'] = 8
        invalid['segmentation']['counts'] = [1]
        a['annotations'].append(invalid)
        self.write(a=a)
        with patch('maskledger.coco.decode_rle', side_effect=decode_rle) as decoder:
            with self.assertRaises(InputError):
                load_coco(self.a)
        decoder.assert_not_called()

    def test_incompatible_dimensions(self):
        a = dataset(); b = dataset()
        b['images'][0].update(width=3, height=5)
        b['annotations'][0]['segmentation']['size'] = [5,3]
        self.write(a,b)
        with self.assertRaises(InputError): audit_coco(self.a,self.b)


def _legacy_previews(a, b):
    """Small-mask oracle: the original full-RGB rendering path."""
    shape = a.shape if a is not None else b.shape
    if a is None:
        a = np.zeros(shape, bool)
    if b is None:
        b = np.zeros(shape, bool)

    def png(rgb):
        image = Image.fromarray(rgb)
        image.thumbnail((384, 384), Image.Resampling.NEAREST)
        buffer = io.BytesIO()
        image.save(buffer, format='PNG')
        return base64.b64encode(buffer.getvalue()).decode('ascii')

    results = {}
    for label, mask, color in [('reference', a, (40, 97, 205)),
                               ('candidate', b, (22, 135, 124))]:
        rgb = np.full((*shape, 3), 242, np.uint8)
        rgb[mask] = color
        results[label] = png(rgb)
    diff = np.full((*shape, 3), 242, np.uint8)
    diff[a & b] = (140, 155, 177)
    diff[a & ~b] = (40, 97, 205)
    diff[b & ~a] = (194, 95, 35)
    results['difference'] = png(diff)
    return results


def _large_masks():
    reference = np.zeros((4096, 4096), dtype=bool)
    reference[1024:3072, 1024:3072] = True
    candidate = np.zeros_like(reference)
    candidate[1536:3584, 1536:3584] = True
    return reference, candidate


def _large_dataset(reference, candidate):
    def segmentation(mask):
        encoded = coco_mask.encode(np.asfortranarray(mask))
        return {'size': list(mask.shape), 'counts': encoded['counts'].decode('ascii')}

    a = dataset()
    a['images'][0].update(width=4096, height=4096)
    a['annotations'][0]['segmentation'] = segmentation(reference)
    b = copy.deepcopy(a)
    b['annotations'][0]['segmentation'] = segmentation(candidate)
    return a, b


class PreviewRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.a = self.root / 'a.json'
        self.b = self.root / 'b.json'

    def test_large_previews_do_not_allocate_full_resolution_rgb(self):
        reference, candidate = _large_masks()
        _previews(np.zeros((1, 1), bool), np.zeros((1, 1), bool))
        gc.collect()
        tracemalloc.start()
        started = time.perf_counter()
        try:
            previews = _previews(reference, candidate)
            elapsed = time.perf_counter() - started
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 32 * 1024**2,
                        f'preview peak {peak / 1024**2:.1f} MiB in {elapsed:.3f}s; '
                        'full-resolution RGB must not be materialized')
        self.assertEqual(set(previews), {'reference', 'candidate', 'difference'})
        for encoded in previews.values():
            with Image.open(io.BytesIO(base64.b64decode(encoded))) as image:
                self.assertEqual(image.mode, 'RGB')
                self.assertLessEqual(max(image.size), 384)

    def test_small_previews_preserve_legacy_png_bytes(self):
        reference = np.zeros((5, 7), dtype=bool)
        candidate = np.zeros_like(reference)
        reference[0:3, 0:3] = True
        reference[4, 6] = True
        candidate[1:4, 2:5] = True
        candidate[3:5, 5:7] = True
        for a, b in [(reference, candidate), (reference, None), (None, candidate)]:
            with self.subTest(reference=a is not None, candidate=b is not None):
                self.assertEqual(_previews(a, b), _legacy_previews(a, b))

    def test_large_audit_preserves_full_resolution_metrics_and_bounded_peak(self):
        reference, candidate = _large_masks()
        a, b = _large_dataset(reference, candidate)
        self.a.write_text(json.dumps(a), encoding='utf-8')
        self.b.write_text(json.dumps(b), encoding='utf-8')
        gc.collect()
        tracemalloc.start()
        started = time.perf_counter()
        try:
            report = audit_coco(self.a, self.b)
            elapsed = time.perf_counter() - started
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 160 * 1024**2,
                        f'audit peak {peak / 1024**2:.1f} MiB in {elapsed:.3f}s')
        self.assertEqual(set(report), {'schema_version', 'tool_version', 'status', 'inputs',
                                       'policy', 'summary', 'findings'})
        self.assertEqual(report['schema_version'], 1)
        self.assertEqual(report['status'], 'changed')
        self.assertEqual(report['summary'], {'changed': 1})
        finding = report['findings'][0]
        self.assertEqual(finding['status'], 'changed')
        self.assertEqual(finding['reasons'], ['pixels_changed'])
        self.assertEqual(set(finding['previews']), {'reference', 'candidate', 'difference'})
        self.assertEqual(finding['metrics'], {
            'reference_area': 4194304,
            'candidate_area': 4194304,
            'intersection': 2359296,
            'union': 6029312,
            'iou': 2359296 / 6029312,
            'added_pixels': 1835008,
            'removed_pixels': 1835008,
            'reference_components': 1,
            'candidate_components': 1,
            'reference_holes': 0,
            'candidate_holes': 0,
            'equal': False,
        })


if __name__ == '__main__': unittest.main()
