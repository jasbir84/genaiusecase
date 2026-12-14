# Compliance matrix, proposal assembly and export (task 12)

Commit 9a464e5 implements 12.1-12.8: an audited compliance status per requirement with a dashboard count, XLSX export and reader, admin-managed templates, approved-only assembly with template ordering, an executive summary, DOCX export, and PDF export behind a `PdfConverter` protocol (`LibreOfficeConverter` is the real implementation). Export is gated by `confirm_pending` (409 with `requires_confirmation`). Property tests 20-23 were added. The coder reports 305 passed, 1 skipped (`test_real_libreoffice_conversion`). I did not re-run the suites.

Watch for: real LibreOffice PDF conversion is untested (soffice not installed, Dockerfile change not built). The coder states this in the commit message and in gaps.md (confirmed).

**Verdict**: APPROVED

## High-level view

The matrix, assembler and exporters are service classes behind repository protocols, exposed through `api/proposals.py`. Routes use the existing project-member dependency, and template management uses the `MANAGE_TEMPLATES` admin action.

PDF conversion sits behind `PdfConverter`. Tests use an injected runner and a fake converter. The one real-conversion test is skipped, and the skip is disclosed.

<details>
<summary>Issues (1)</summary>

1. **Real PDF conversion unverified** — the LibreOffice path and the `libreoffice-writer` Dockerfile change were never run. Build the image and run the skipped test before release (informational, already disclosed).

</details>

<details><summary>Details</summary>

## Spec conformance checks

tasks.md changed only in checkboxes: 12 and 12.1-12.8 are ticked, including the optional 12.2, 12.4, 12.6 and 12.7 (confirmed). requirements.md and design.md are untouched (confirmed). Each property test carries the required comment: Property 20 (matrix mirrors requirements), 21 (export round trip), 22 (approved-only), 23 (template order). `conftest.py` registers a Hypothesis profile with `max_examples=100`, and the new tests do not override it (confirmed).

## Secrets and requirement 6.6

A grep of the added lines for the project id, key material and secret patterns found nothing (confirmed). No access-control code changed. The diff only imports `Action`, `Role` and `User` and asserts an ACCESS_DENIED audit entry in tests, so the 6.6 hook is as it was (confirmed).

## Not tested

The real LibreOffice conversion.

</details>

<details><summary>File map</summary>

Full diff: `git show 9a464e5`. Changed: `services/compliance.py` and `services/proposal.py` (new), `api/proposals.py` (new routes), `repositories.py` and `object_store.py` (persistence), `main.py` (wiring), `config.py`, `Dockerfile` (libreoffice-writer), unit and integration tests, tasks.md (checkboxes), gaps.md.

</details>
