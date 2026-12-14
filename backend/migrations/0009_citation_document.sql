-- A Citation must outlive its Passage so the stale-citation warning can show that the source
-- document was deleted (Req 8.3, Property 18). The Passage foreign key is dropped and the
-- document id is stored beside the passage id. Neither column references another table now.
ALTER TABLE citations DROP CONSTRAINT citations_passage_id_fkey;
ALTER TABLE citations ADD COLUMN document_id uuid;
UPDATE citations c SET document_id = p.document_id FROM passages p WHERE p.id = c.passage_id;
