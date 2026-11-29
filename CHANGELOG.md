# Changelog

## 0.1.3 — 2026-11-30

- Downsample masks before RGB preview colorization to avoid full-resolution preview buffers, while retaining full-resolution numerical metrics and schema-1 output compatibility.

## Unreleased

## 0.1.2 — 2026-11-28

- Complete independent scoped re-review of the installed-wheel, lock-recovery and single-decode changes.
- Current source version. Publication status and supported environments are documented in [README.md](README.md).

- Align public governance, bilingual quickstarts, issue templates, and documentation validation.
- Build wheel/sdist before CI installation, test the actual wheel with isolated imports, and reject checkout-source masking.
- Reclaim only verifiably abandoned output locks using bounded ownership metadata and Linux/Windows process-start identity; serialize cooperating acquisition with an OS-released guard and preserve the hostile-filesystem boundary.
- Validate all COCO segmentations without allocating masks during load, then decode each audited annotation side once without retaining all masks.

## 0.1.1

- Current source version. Publication status and supported environments are documented in [README.md](README.md).
