-- Quiesce private writes without deleting member data. Run after draining the member gateway.
BEGIN;
SET LOCAL lock_timeout='5s';
REVOKE INSERT,UPDATE,DELETE ON knowledge.folders,knowledge.bookmarks,knowledge.highlights,knowledge.notes FROM kn_app;
REVOKE INSERT ON knowledge.anchors,knowledge.operations FROM kn_app;
COMMIT;
