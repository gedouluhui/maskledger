# Changelog

## Unreleased

- Align public governance, bilingual quickstarts, issue templates, and documentation validation.
- Build wheel/sdist before CI installation, test the actual wheel with isolated imports, and reject checkout-source masking.
- Reclaim only verifiably abandoned output locks using bounded ownership metadata and Linux/Windows process-start identity; document the cooperating-writer boundary.
- Validate all COCO segmentations without allocating masks during load, then decode each audited annotation side once without retaining all masks.

## 0.1.1

- Current source version. Publication status and supported environments are documented in [README.md](README.md).
