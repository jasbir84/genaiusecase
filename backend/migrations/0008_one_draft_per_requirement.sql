-- A Requirement has at most one Draft_Response; versions hold the history (Req 7.6, Property 15).
-- This also stops two concurrent generate calls from creating two drafts.
CREATE UNIQUE INDEX draft_responses_requirement_uniq ON draft_responses (requirement_id);
