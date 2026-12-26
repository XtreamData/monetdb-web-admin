-- Schema version 10: rows that are deleted but still take space, as sys.deltas counts them.
-- tuple_count is without them from now on. Older measurements have no number here, and count them in tuple_count.

ALTER TABLE webadmin.table_sizes ADD COLUMN deleted_count BIGINT;
