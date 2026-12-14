-- Restore exactly the write privileges of 001 after verifying the service image.
BEGIN;
SET LOCAL lock_timeout='5s';
GRANT INSERT,UPDATE,DELETE ON knowledge.folders,knowledge.bookmarks,knowledge.highlights,knowledge.notes TO kn_app;
GRANT INSERT ON knowledge.anchors,knowledge.operations TO kn_app;
COMMIT;
