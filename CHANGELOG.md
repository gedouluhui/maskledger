# Changelog

## 0.1.3 — 2026-11-30

- Downsample masks before RGB preview colorization to avoid full-resolution preview buffers, while retaining full-resolution numerical metrics and schema-1 output compatibility.

## Unreleased

- Add opt-in deterministic component records with area, `[x, y, width, height]` bboxes and hole records; canonical raster-order IDs are independent of SciPy label numbering.
- Add positive-overlap merge/split/appear/disappear events with pixel evidence, including many-to-many changes; disjoint pure translation is never labeled a merge.
- Add explicit `hole_filled` / `hole_opened` changed-membership area and bbox witnesses, including partial fills and ring openings. Cover one-pixel bridges and ring holes with regression fixtures.
- Expose component evidence through `--components`, `audit_coco(..., component_analysis=True)`, HTML and the real auditor's demo. Schema-1 defaults and full-resolution pixel metrics remain compatible; no version bump.
- Run CI on `v*` tags as well as branch pushes, pull requests and manual dispatch. / 增加 `v*` 标签触发，同时保留分支、PR 与手动触发。

## 0.1.2 — 2026-11-28

- Complete independent scoped re-review of the installed-wheel, lock-recovery and single-decode changes.
- Current source version. Publication status and supported environments are documented in [README.md](README.md).

- Align public governance, bilingual quickstarts, issue templates, and documentation validation.
- Build wheel/sdist before CI installation, test the actual wheel with isolated imports, and reject checkout-source masking.
- Reclaim only verifiably abandoned output locks using bounded ownership metadata and Linux/Windows process-start identity; serialize cooperating acquisition with an OS-released guard and preserve the hostile-filesystem boundary.
- Validate all COCO segmentations without allocating masks during load, then decode each audited annotation side once without retaining all masks.

## 0.1.1

- Current source version. Publication status and supported environments are documented in [README.md](README.md).
