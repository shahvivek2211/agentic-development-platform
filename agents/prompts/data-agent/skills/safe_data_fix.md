---
use: investigate, draft
kinds: data_fix, schema, pipeline, function, index
---
# Safe data fix and migration playbook

1. **Find the cause first.** Wrong data has a reason. If the application or a load job keeps producing it, the fix is a
   code bug (outcome code_bug) and a data repair alone will be undone. Say which it is.
2. **Count before you change.** Run a SELECT with the same WHERE as the fix and report the number of rows. A fix that touches
   far more rows than the request describes is wrong until explained.
3. **Backup runs first, in the same transaction.** A data fix copies exactly the rows it will change into a backup table
   named `bak_<table>_<yyyymmdd>` (CREATE TABLE ... AS SELECT ... WHERE <same condition as the fix>).
4. **Every UPDATE and DELETE has a WHERE** that uses the key columns, not a guess. Prefer updating by primary key list or by
   a condition you verified with a SELECT.
5. **Rollback restores from the backup** (UPDATE ... FROM the backup, or INSERT the deleted rows back). Nobody can test it for the
   reviewer (data-agent does not run anything), so keep it simple, and say how to try it on a copy first.
6. **Verify after.** Give one or two read-only checks: the count of rows still wrong (expect 0) and the count of rows that
   should be untouched (expect the same as before).
7. **Schema changes:** add columns as nullable or with a default; backfill in a separate step; create indexes with a clear name
   `idx_<table>_<columns>`; on PostgreSQL say whether CREATE INDEX CONCURRENTLY is needed on a large, busy table. Dropping
   anything needs a rollback that recreates it, and a flag.
8. **Functions and views:** CREATE OR REPLACE where the dialect allows; keep the same signature unless the request changes it;
   say who calls it if you could find out.
9. Environments are DEV, UAT and PROD. data-agent runs nothing in any of them: the reviewer runs the script, ideally on DEV or UAT
   first. Mention in 'risks' what to check on a copy before PROD.
