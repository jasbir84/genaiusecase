-- Pages of a PDF that had no text and could not be read by OCR (Req 2.4, design.md error handling).
ALTER TABLE rfp_files ADD COLUMN unreadable_pages integer[] NOT NULL DEFAULT '{}';
