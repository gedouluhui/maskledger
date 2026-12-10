# MaskLedger

[![CI](https://github.com/gedouluhui/maskledger/actions/workflows/ci.yml/badge.svg)](https://github.com/gedouluhui/maskledger/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/gedouluhui/maskledger?label=release&sort=semver)](https://github.com/gedouluhui/maskledger/releases)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://github.com/gedouluhui/maskledger/blob/main/pyproject.toml)
[![License](https://img.shields.io/github/license/gedouluhui/maskledger)](LICENSE)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/gedouluhui/maskledger/badge)](https://securityscorecards.dev/viewer/?uri=github.com/gedouluhui/maskledger)

![Recorded terminal session](docs/assets/demo.svg)

*The demo writes a reference capture and a candidate produced by a lossy conversion. Comparing the reference with itself exits 0; comparing it with the candidate exits 1 and names four changed instances. Paths shortened; every other character is the recorded output. Raw transcript: [docs/assets/demo.txt](docs/assets/demo.txt).*

**Find the structure your segmentation conversion lost.**

[Interactive demo](https://gedouluhui.github.io/maskledger/) · [中文](README.zh-CN.md) · [Offline example](docs/index.html) · [MIT license](LICENSE)

A mask can have a high overlap score and still lose a hole, join two separate objects, or erase a thin structure. MaskLedger compares **two COCO instance-segmentation annotation files** and produces inspectable pixel and topology evidence—without a model, image upload, database, or running service.

## Try it

Python 3.11 or newer:

```sh
git clone https://github.com/gedouluhui/maskledger.git
cd maskledger
python -m pip install .
maskledger demo --out demo-output
```

Open `demo-output/index.html`. Select the filled ring, connected islands, one-pixel shift, unchanged rectangle, or lost component. The demo runs the real auditor on self-authored annotations; the results are not prewritten. Its component and hole controls are checked before publication.

The committed `docs/index.html` is an actual generated report. Download and open it locally for an installation-free look. It makes no network requests.

## Audit your conversion

```sh
maskledger compare before.json after.json --out conversion-report
```

The default identity contract is **identical annotation IDs, image IDs and image dimensions**. Reordering annotations is harmless. Missing and extra annotations remain explicit; no nearest-shape matcher silently pairs them away.

If your converter changed annotation IDs, supply a one-to-one mapping:

```json
[
  {"reference_id": 7, "candidate_id": 42},
  {"reference_id": 8, "candidate_id": 43}
]
```

```sh
maskledger compare before.json after.json --id-map mapping.json --out mapped-report
```

When a mapping is supplied, unmapped annotations are missing/extra—even if their IDs happen to agree. Mapping bytes are hashed from the same read used for the audit.

### Component and hole events (opt-in)

```sh
maskledger compare before.json after.json --components --out component-report
```

Each compared instance gains a `components` section in `report.json` and an expandable evidence panel in HTML. It contains deterministic reference/candidate component records (`id`, `area`, `bbox` as `[x, y, width, height]`, and hole records) plus:

- `merge`: multiple reference components overlap one candidate component;
- `split`: one reference component overlaps multiple candidate components;
- `appear` / `disappear`: no positive-overlap counterpart;
- `hole_filled` / `hole_opened`: explicit changed-hole-membership area and bbox witnesses, including partial fills and a ring opened to the exterior.

Component IDs (`c1`, `c2`, …) follow raster order, never SciPy label numbers. Merge and split events include positive pixel-overlap counts; appear/disappear events have empty overlap lists because they have no positive-overlap counterpart. A many-to-many change can produce both a merge and a split. Disjoint pure translation produces disappear/appear evidence, **not** a merge. These are structural observations within an already declared instance pairing; they do not infer annotation identity or conversion cause. Hole witnesses are reported only for components with an overlap relation, avoiding double-counting an entirely disappearing component.

This analysis is disabled by default to retain the exact schema-1 report shape and resource profile. `audit_coco(..., component_analysis=True)` enables it from Python. Pixel metrics and previews remain full-resolution measurements; component IDs are local to each finding and are not stable across unrelated comparisons. Derived component bboxes are evidence, not validation of COCO's declared bbox field.

### What you get

- Reference / candidate / difference previews, filterable by instance and status.
- Pixel IoU, intersection, union, area, added and removed pixels.
- Connected components and holes under an explicit digital topology convention.
- Separate missing, extra, category-ID/name and crowd changes.
- `report.json` with input SHA256s, rasterizer version, policy and every finding; the HTML uses the same results.

A difference is **not automatically a bad label or converter bug**. Sometimes the destination format intentionally cannot represent the original structure. Without conversion logs, MaskLedger reports the difference—not an invented cause.

| Exit | Meaning |
|---|---|
| `0` | Complete comparison; all declared instances equivalent |
| `1` | Complete comparison; at least one change/missing/extra instance |
| `2` | Invalid, unsupported, over-budget input, or no reference instances |

`demo` exits zero only after its known changed and unchanged controls are correctly produced. This does not relabel the demo's changed annotations as equivalent.

## Exact scope

**Supported:** COCO polygon lists and compressed/uncompressed COCO RLE; same-space 2D instance masks; integer IDs; one-to-one identity maps. Crowds are not silently skipped. Polygon lists use COCO's union rasterization, not a hole-aware vector format.

**Not supported:** direct YOLO text/LabelMe import, inferred matching, image-content/EXIF checks, automatic label repair, semantic truth, model quality, bounding-box or keypoint auditing. Normalize those formats to the supported representation using your existing conversion pipeline, preserving identity, then audit the before/after artifacts.

Topology uses **8-connected foreground and 4-connected background**. Empty union means undefined IoU (`null`), not a perfect score. Byte identity of JSON is not required; equivalent masks may use different encodings. Polygon coordinates outside the image rectangle are explicitly rejected in this version.

Default resource limits: 32 MiB JSON; 10,000 entries per collection; 16,777,216 pixels per mask; 268,435,456 cumulative mask pixels per input; 100,000 polygon vertices and 500,000 estimated 5× raster-edge steps per annotation. The edge budget bounds an expansion that a vertex count alone does not control. RLE has bounded runs and integer expansion. These are workload guards, **not a security sandbox or a hard process-memory guarantee**.

At most 80 instances receive embedded previews, each reduced to a maximum side of 384 pixels. Masks are downsampled before RGB colorization, so preview generation never creates a full-resolution RGB buffer. All numerical findings remain present. Numerical measurements always use full-resolution masks. HTML converts large integer IDs to decimal strings to avoid JavaScript precision loss; archived JSON retains integer IDs.

Input annotations are read-only. Output directories must be new. By default source image files are not opened at all. Reports contain category names and mask previews: review them before sharing your own data.

### Output lock ownership and recovery

Publication reserves a sibling `.<output-name>.lock` with `O_EXCL` and records bounded JSON fields: `schema_version`, `pid`, `process_start`, `host`, `created_at`, and a unique `nonce`. The process-start token is `null` only when the platform cannot provide one. Linux identity combines `/proc/<pid>/stat` start ticks with boot identity; Windows queries process creation time through Win32 with limited rights. No dependency is added for identity checks.

A same-host lock is reclaimed only when the owner is verifiably absent, or PID reuse is proven by a different available process-start token. A live PID with unavailable identity, another host, malformed/partial metadata, permission ambiguity, and I/O uncertainty all fail closed and preserve the lock. Age alone never proves abandonment. Cooperating writers under the same user account first hold an OS-backed per-destination acquisition guard (`flock` or Windows byte-range locking) in a fixed per-user cache, keyed by canonical real path and platform case policy. It is independent of `TEMP`/`TMPDIR`, so stale inspection, move and fresh lock creation cannot interleave through path aliases; the guard is released automatically if a process exits or crashes. Before removing a verified stale path, MaskLedger moves it aside and verifies that the moved inode is the one inspected; an unexpected replacement is preserved. This protects cooperating writers, not hostile filesystem replacement, forced unlinking, or power loss. Confirm that no transaction owns a destination before manually removing a lock.

Loading validates every segmentation, including unmatched annotations, without allocating its boolean mask. The audit decodes only masks it compares or previews, one at a time; it does not retain all decoded arrays. Schema-1 reports, pixel/topology semantics, and resource budgets are unchanged.

## Python API

```python
import numpy as np
from maskledger.metrics import compare_masks
from maskledger.audit import audit_coco

reference = np.ones((5, 5), dtype=bool)
reference[2, 2] = False
candidate = np.ones((5, 5), dtype=bool)
print(compare_masks(reference, candidate)["reference_holes"])  # 1
report = audit_coco("before.json", "after.json", component_analysis=True)
print(report["findings"][0]["components"]["events"])
```

## Why another tool?

[Datumaro](https://open-edge-platform.github.io/datumaro/latest/docs/command-reference/compare.html) already compares datasets. [FiftyOne](https://docs.voxel51.com/user_guide/evaluation/detections.html) already offers mask IoU and interactive inspection. MaskLedger does not claim those capabilities are novel. Its narrower workflow is an offline, explicit-identity **conversion-loss evidence package**, including holes/components, coverage accounting and a shareable standalone report. Use the larger tools when you need dataset management, inferred matching or model evaluation.

## Development and verification

```sh
python -m pip install build==1.2.2.post1 setuptools==77.0.3 wheel==0.45.1
# Source tests are useful while editing; explicitly opt out of installed-artifact checks.
PYTHONPATH=src python -m unittest discover -s tests -v
# Mutation checks deliberately modify temporary source copies, never the installed wheel.
python scripts/test_mutants.py --source
python scripts/check_docs.py
python -m build --no-isolation
python scripts/verify_distribution.py --out artifacts/installed-check
```

CI uses the pinned build tools above, builds the wheel and sdist before installation, installs the actual wheel with its dependencies, and runs `python -I -m unittest discover -s tests -v` with `LEDGER_TEST_INSTALLED=1` and no `PYTHONPATH`. The installed-artifact test fails if `maskledger.__file__` resolves under the checkout's `src`. CLI subprocess tests also use isolated imports in this mode. The distribution checker builds from the sdist, installs into a fresh virtual environment, and runs the full suite and demo outside the source tree. Its source-mutation phase is explicitly separate.

Tests include hand-authored topology cases, a one-pixel bridge and ring-opening fixture, reversed SciPy label numbering, disjoint translation, partial hole-fill witnesses, compressed RLE checks against pycocotools, real CLI output/exit codes, malicious label text, exact large-ID browser data, malformed JSON and native raster-expansion limits, stale-lock ownership/recovery, Linux/Windows process identity, and one-decode-per-audited-annotation accounting. Tests establish these contracts, not universal correctness or dataset accuracy. Core code received an independent review and a scoped verification of the resulting fixes. Version 0.1.1 made report publication transactional and shipped a source archive that rebuilds its wheel and re-runs the installed CLI in a fresh environment. The installed-wheel CI, stale-lock recovery, single-decode and later ownership-aware lock changes have since completed independent scoped re-review; real-world user validation remains open.

Please report a minimal synthetic before/after pair, command, Python/dependency versions and expected result. Do not post confidential annotations. Small adapters and independent regression cases are welcome; avoid broad new format support without a stated pixel/identity contract.

## License and dependencies

Original code and self-authored demo annotations: MIT. NumPy, Pillow, SciPy and pycocotools retain their own licenses (BSD-family / MIT-CMU and bundled third-party notices as applicable). No Ultralytics code, model weights, external datasets, private media or standalone third-party binaries are bundled. AI assistance was used for implementation and review; the executable checks and scope above are the basis for claims.

## Quickstart and support

### Problem
Find pixel and topology structure lost when converting between two COCO instance-segmentation annotation files.

### Install
```sh
python -m pip install .
```

### Success
```sh
maskledger demo --out demo-output
```
Expected: The real auditor reproduces its known changed and unchanged controls; exit 0.

### Deliberate failure
```sh
maskledger compare demo-output/reference.json demo-output/candidate.json --out conversion-report
```
Expected: The changed synthetic annotations produce a changed report and exit 1.

### Evidence and coverage boundaries
Evidence includes hand-authored topology cases, compressed RLE checks against pycocotools, real CLI output and exit codes, malicious label text, exact large-ID browser data, malformed JSON, native raster limits, stale-lock recovery and process identity, decoder-count accounting, mutation checks, and clean installed-wheel execution. A difference is not automatically a bad label or converter bug without conversion logs.

### Support status
Version 0.1.3 supports Python 3.11+ and the documented COCO polygon/RLE subset. The installed-wheel, single-decode and crash-recoverable lock changes have completed independent scoped re-review; real-world user validation remains outstanding. Maintenance is best-effort with no SLA.

### Limitations
Direct YOLO/LabelMe import, inferred matching, image-content checks, automatic repair, semantic truth, and model quality are outside scope. Topology is 8-connected foreground with 4-connected background; workload guards are not a security sandbox or hard memory guarantee. Output-lock recovery assumes cooperating writers and is not a defense against hostile filesystem replacement.
