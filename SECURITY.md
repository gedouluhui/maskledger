# Security

## Supported versions

Only the current `world-class/v2` source line for **MaskLedger 0.1.3** is considered for fixes. Older snapshots are unsupported. This is a best-effort project with no SLA, production support, or guarantee that every reported issue will receive a fix.

## Reporting a vulnerability

Do not include credentials, private data, proprietary inputs, personal paths, or unreduced production artifacts in public issues. Report vulnerabilities privately through [GitHub Security Advisories](https://github.com/gedouluhui/maskledger/security/advisories/new). Include the affected version or commit, operating system, runtime/dependency versions, a minimal sanitized reproduction, and the security impact you observed.

## Security boundaries

The auditor reads local COCO JSON and does not open source images by default. Reports contain category names and mask previews; resource limits are workload guards, not a hostile-input sandbox.

Hashes and fingerprints identify bytes or normalized inputs; they are not signatures or proof of trust. Review generated reports before sharing because metadata, names, prompts, queries, or previews may still be sensitive.

Output locks are untrusted local files. MaskLedger reads bounded metadata and fails closed on malformed records, host mismatch, permission ambiguity, or unavailable live-owner identity. Recovery requires verified process absence or a process-start mismatch proving PID reuse; lock age is not evidence. The protocol assumes cooperating writers and does not protect against hostile filesystem replacement, forced unlinking, or power loss. Do not manually remove a lock until no transaction owns its destination.
