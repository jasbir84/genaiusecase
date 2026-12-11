-- A section whose requirement extraction failed twice (invalid LLM output) is flagged so the
-- outline can report it (design.md Requirement_Extractor: "extraction_failed").
ALTER TABLE sections ADD COLUMN extraction_failed boolean NOT NULL DEFAULT false;
