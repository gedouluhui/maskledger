import json
from pathlib import Path
import tempfile
import tracemalloc
import unittest
from unittest.mock import patch

import numpy as np
from scipy import ndimage

from maskledger.audit import audit_coco
from maskledger.components import component_records, compare_components
from maskledger.errors import InputError


def one_pixel_bridge():
    reference = np.zeros((5, 7), dtype=bool)
    reference[1:4, 0:2] = True
    reference[1:4, 5:7] = True
    candidate = reference.copy()
    candidate[2, 2:5] = True
    return reference, candidate


def ring_hole():
    reference = np.ones((7, 7), dtype=bool)
    reference[2:5, 2:5] = False
    candidate = reference.copy()
    candidate[3, 0:3] = False  # A one-pixel-wide channel reaches the image exterior.
    return reference, candidate


_REAL_LABEL = ndimage.label


def labels_reversed(mask, structure=None, *args, **kwargs):
    labels, count = _REAL_LABEL(mask, structure, *args, **kwargs)
    remap = np.array([0, *range(count, 0, -1)])
    return remap[labels], count


class ComponentTests(unittest.TestCase):
    def test_records_have_canonical_ids_area_bbox_and_holes(self):
        mask = np.zeros((7, 9), dtype=bool)
        mask[1:4, 1:4] = True
        mask[2, 2] = False
        mask[5:7, 6:9] = True
        records = component_records(mask)
        self.assertEqual([r['id'] for r in records], ['c1', 'c2'])
        self.assertEqual([r['area'] for r in records], [8, 6])
        self.assertEqual([r['bbox'] for r in records], [[1, 1, 3, 3], [6, 5, 3, 2]])
        self.assertEqual(records[0]['holes'], [
            {'id': 'h1', 'area': 1, 'bbox': [2, 2, 1, 1]}])
        self.assertEqual(records[1]['holes'], [])

    def test_ordering_independent_of_scipy_label_ids(self):
        reference, candidate = one_pixel_bridge()
        expected = compare_components(reference, candidate)
        with patch('maskledger.components.ndimage.label', side_effect=labels_reversed):
            self.assertEqual(compare_components(reference, candidate), expected)
            self.assertEqual(component_records(reference), component_records(reference))

    def test_one_pixel_bridge_is_merge_with_overlap_evidence(self):
        reference, candidate = one_pixel_bridge()
        result = compare_components(reference, candidate)
        self.assertEqual(len(result['reference']), 2)
        self.assertEqual(len(result['candidate']), 1)
        self.assertEqual([e['type'] for e in result['events']], ['merge'])
        event = result['events'][0]
        self.assertEqual(event['reference_ids'], ['c1', 'c2'])
        self.assertEqual(event['candidate_ids'], ['c1'])
        self.assertEqual(event['overlaps'], [
            {'reference_id': 'c1', 'candidate_id': 'c1', 'pixels': 6},
            {'reference_id': 'c2', 'candidate_id': 'c1', 'pixels': 6}])
        self.assertEqual(event['added_pixels'], 3)

    def test_split_and_appear_disappear(self):
        reference, candidate = one_pixel_bridge()
        result = compare_components(candidate, reference)
        self.assertEqual([e['type'] for e in result['events']], ['split'])
        self.assertEqual(result['events'][0]['removed_pixels'], 3)
        reference = np.zeros((5, 5), bool); reference[1, 1] = True
        candidate = np.zeros_like(reference); candidate[3, 3] = True
        result = compare_components(reference, candidate)
        self.assertEqual([e['type'] for e in result['events']], ['disappear', 'appear'])
        self.assertEqual(result['events'][0]['candidate_ids'], [])
        self.assertEqual(result['events'][1]['reference_ids'], [])

    def test_pure_translation_is_not_merge(self):
        reference = np.zeros((9, 25), bool)
        reference[2:5, 1:4] = True
        reference[2:5, 7:10] = True
        candidate = np.zeros_like(reference)
        candidate[:, 10:] = reference[:, :-10]
        result = compare_components(reference, candidate)
        self.assertEqual([e['type'] for e in result['events']],
                         ['disappear', 'disappear', 'appear', 'appear'])
        self.assertNotIn('merge', [e['type'] for e in result['events']])

    def test_hole_fill_and_open_are_explicit_area_witnesses(self):
        reference = np.ones((5, 5), bool); reference[2, 2] = False
        filled = compare_components(reference, np.ones_like(reference))
        self.assertEqual(filled['events'], [])
        self.assertEqual(filled['hole_events'], [{
            'type': 'hole_filled', 'id': 'h1', 'area': 1, 'bbox': [2, 2, 1, 1],
            'reference_component_id': 'c1', 'candidate_component_id': 'c1'}])
        opened = compare_components(np.ones_like(reference), reference)
        self.assertEqual(opened['events'], [])
        self.assertEqual(opened['hole_events'][0]['type'], 'hole_opened')
        self.assertEqual(opened['hole_events'][0]['area'], 1)

    def test_ring_hole_does_not_become_component_appear(self):
        reference, candidate = ring_hole()
        result = compare_components(reference, candidate)
        self.assertEqual(result['events'], [])
        self.assertEqual(result['hole_events'], [{
            'type': 'hole_opened', 'id': 'h1', 'area': 9, 'bbox': [2, 2, 3, 3],
            'reference_component_id': 'c1', 'candidate_component_id': 'c1'}])
        self.assertEqual(result['reference'][0]['holes'][0]['area'], 9)
        self.assertEqual(result['candidate'][0]['holes'], [])

    def test_partial_hole_fill_reports_only_changed_area(self):
        reference = np.ones((7, 7), bool)
        reference[2:5, 2:5] = False
        candidate = reference.copy()
        candidate[2, 2] = True
        result = compare_components(reference, candidate)
        self.assertEqual(result['events'], [])
        self.assertEqual(result['hole_events'], [{
            'type': 'hole_filled', 'id': 'h1', 'area': 1, 'bbox': [2, 2, 1, 1],
            'reference_component_id': 'c1', 'candidate_component_id': 'c1'}])

    def test_split_hole_fill_is_attributed_to_secondary_candidate(self):
        reference = np.ones((9, 9), dtype=bool)
        reference[4, 7] = False
        candidate = np.zeros_like(reference)
        candidate[:, :5] = reference[:, :5]
        candidate[:, 6:] = reference[:, 6:]
        candidate[4, 7] = True

        result = compare_components(reference, candidate)

        self.assertEqual(result['events'][0]['type'], 'split')
        self.assertEqual(result['events'][0]['overlaps'], [
            {'reference_id': 'c1', 'candidate_id': 'c1', 'pixels': 45},
            {'reference_id': 'c1', 'candidate_id': 'c2', 'pixels': 26}])
        self.assertEqual(result['hole_events'], [{
            'type': 'hole_filled', 'id': 'h1', 'area': 1, 'bbox': [7, 4, 1, 1],
            'reference_component_id': 'c1', 'candidate_component_id': 'c2'}])

    def test_many_to_many_hole_events_are_candidate_specific_without_duplicates(self):
        reference = np.zeros((9, 9), dtype=bool)
        reference[:, :4] = True
        reference[:, 5:] = True
        reference[2, 1] = False
        reference[6, 7] = False
        candidate = np.zeros_like(reference)
        candidate[:4, :] = True
        candidate[5:, :] = True
        candidate[2, 1] = True
        candidate[6, 7] = True

        result = compare_components(reference, candidate)

        self.assertEqual([event['type'] for event in result['events']],
                         ['merge', 'merge', 'split', 'split'])
        self.assertEqual(result['hole_events'], [
            {'type': 'hole_filled', 'id': 'h1', 'area': 1, 'bbox': [1, 2, 1, 1],
             'reference_component_id': 'c1', 'candidate_component_id': 'c1'},
            {'type': 'hole_filled', 'id': 'h1', 'area': 1, 'bbox': [7, 6, 1, 1],
             'reference_component_id': 'c2', 'candidate_component_id': 'c2'}])

    def test_empty_component_scale_comparison_stays_within_memory_ceiling(self):
        """4096x4096 inputs must not allocate full-resolution component labels.

        The 128 MiB tracemalloc peak ceiling excludes the two preallocated input
        masks and deliberately has no wall-clock threshold, avoiding CI timing
        flakiness while still catching full-resolution int32 label maps.
        """
        reference = np.zeros((4096, 4096), dtype=bool)
        candidate = np.zeros_like(reference)
        tracemalloc.start()
        try:
            result = compare_components(reference, candidate)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(result, {'reference': [], 'candidate': [],
                                  'events': [], 'hole_events': []})
        self.assertLess(peak, 128 * 1024 * 1024,
                        f'component comparison peaked at {peak / 1024 / 1024:.1f} MiB')

    def test_empty_and_invalid_masks(self):
        result = compare_components(np.zeros((2, 3), bool), np.zeros((2, 3), bool))
        self.assertEqual(result['events'], [])
        self.assertEqual(result['hole_events'], [])
        for a, b in [(np.zeros((2, 2)), np.zeros((2, 2), bool)),
                     (np.zeros((2, 2), bool), np.zeros((3, 2), bool))]:
            with self.assertRaises(InputError):
                compare_components(a, b)


class ComponentAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.a, self.b = Path(self.tmp.name)/'a.json', Path(self.tmp.name)/'b.json'

    def write(self, a, b):
        def rle(mask):
            values = mask.ravel(order='F')
            runs, current, length = [], False, 0
            for value in values:
                if bool(value) == current:
                    length += 1
                else:
                    runs.append(length); length = 1; current = not current
            runs.append(length)
            return {'size': list(mask.shape), 'counts': runs}

        for path, mask in [(self.a, a), (self.b, b)]:
            path.write_text(json.dumps({
                'images': [{'id': 1, 'width': mask.shape[1], 'height': mask.shape[0], 'file_name': 'x.png'}],
                'categories': [{'id': 1, 'name': 'shape'}],
                'annotations': [{'id': 1, 'image_id': 1, 'category_id': 1, 'iscrowd': 0,
                                 'segmentation': rle(mask)}]
            }), encoding='utf-8')

    def test_opt_in_preserves_schema_and_full_resolution_metrics(self):
        a, b = one_pixel_bridge(); self.write(a, b)
        legacy = audit_coco(self.a, self.b)
        self.assertNotIn('components', legacy['findings'][0])
        report = audit_coco(self.a, self.b, component_analysis=True)
        self.assertEqual(report['schema_version'], 1)
        self.assertEqual(report['policy']['component_analysis'], True)
        self.assertEqual(report['findings'][0]['metrics'], legacy['findings'][0]['metrics'])
        self.assertEqual(report['findings'][0]['components']['events'][0]['type'], 'merge')
        self.assertEqual(audit_coco(self.a, self.b, component_analysis=False), legacy)


if __name__ == '__main__':
    unittest.main()
