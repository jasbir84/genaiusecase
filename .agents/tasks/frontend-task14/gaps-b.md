# Frontend Group B (14.4-14.6) gaps

- No endpoint returns the draft id for a requirement (MatrixRow has none). The matrix generates a draft
  (navigates to /drafts/:id) or opens a draft by id typed in. A requirement with an existing draft gets a 409 on
  generate and no way to find its id from the UI. Suggest adding `draft_id` to MatrixRow.
- Matrix "Generate draft" uses fixed tone formal and length standard. Tone and length are selectable only on refine.
- Citation view has no link to the original file (files are not stored).
- Audit date filters use a datetime-local input converted to UTC ISO. Actor and project filters take UUIDs
  (no user list endpoint).
- Evaluation items take a passage UUID typed by hand.
- Proposal screen does not edit templates (Administrator template editing is not built).
- Product decisions from backend gaps.md (edit of IN_REVIEW draft, approve clears needs_review, matrix status not
  auto-applied from suggestion, one rating per draft) are shown as the backend returns them.
