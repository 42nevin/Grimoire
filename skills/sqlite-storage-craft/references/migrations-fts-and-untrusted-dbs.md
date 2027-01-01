# 12-Step Schema Migrations, FTS5, Dual-Store Seams & Hostile-DB Hardening

## 1. Exact 12-Step Table Rebuild Procedure (`lang_altertable`)

Never `ALTER TABLE X RENAME TO old_X` before creating the replacement table: SQLite (`>= 3.25/3.26`) rewrites triggers, views, and foreign-key references pointing at `X` to `old_X`, corrupting schema links when `old_X` is dropped. Also note `PRAGMA foreign_keys=OFF/ON` is a silent **no-op** inside an active transaction, and `ALTER COLUMN … SET/DROP NOT NULL` requires SQLite `>= 3.53.0` (`ast-grep` has no built-in SQL grammar—verify migrations directly with `PRAGMA foreign_key_check` and `'integrity-check', 1`):

1. Verify no transaction is active, record `PRAGMA foreign_keys` and disable enforcement for the rebuild. On any failure roll back and restore enforcement outside the transaction.
2. `BEGIN IMMEDIATE;`
3. Save indexes and triggers from `sqlite_schema` for `tbl_name = 'X'`; also find dependent views and triggers on other tables, including indirect references.
4. `CREATE TABLE new_X (...) STRICT;` with the revised schema.
5. `INSERT INTO new_X (col1, ...) SELECT col1, ... FROM X;`
6. Verify the copy (keys, values, counts). Drop affected views and external triggers in dependency order before `DROP TABLE X;`.
7. `ALTER TABLE new_X RENAME TO X;`
8. Recreate saved objects in dependency order, adjusting definitions as needed; query affected views to confirm valid results.
9. Run `PRAGMA foreign_key_check;`—**if any row returns, `ROLLBACK` and abort**.
10. Advance schema version (`PRAGMA user_version = <N>` or migration ledger row) inside the same transaction.
11. `COMMIT;`
12. Restore and verify the required `foreign_keys` setting outside the transaction; run `PRAGMA optimize;`.

For multi-version or local-first rolling upgrades, use **expand → migrate/backfill in bounded `BEGIN IMMEDIATE` batches → contract**, rejecting DB files whose format version exceeds the binary's supported ceiling rather than mutating unknown future schemas.

## 2. FTS5 External-Content & Crash-Consistent Dual-Store Projections

- **FTS5 external content (`CREATE VIRTUAL TABLE docs_fts USING fts5(title, body, content='docs', content_rowid='id')`)**:
  - FTS5 reads raw column text from `docs`, so deleting or updating `docs` without feeding the **exact pre-update values** to FTS5 corrupts inverted lists (`SQLITE_CORRUPT_VTAB`).
  - On insert, index the new row (`rowid = new.id`). On update, remove the old entry then add the new one. On delete, remove only the old entry. Use exact pre-change values for removal:
    `INSERT INTO docs_fts(docs_fts, rowid, title, body) VALUES('delete', old.id, old.title, old.body);`
  - After backfill, check parity with `INSERT INTO docs_fts(docs_fts, rank) VALUES('integrity-check', 1);`. Without `1` it checks only the index. For known projection drift, repair the writer, rebuild from authoritative content (`'rebuild'`), then recheck parity and representative `MATCH` results.
- **Dual-store / CRDT / blob seams**: never dual-write an external blob/CRDT store and SQLite without an atomic ordering contract:
  - *Log-primary (e.g., append-only CRDT/event store + SQLite index)*: durably flush the authoritative op-log first, then update SQLite rows **and** the applied frontier/offset watermark in one `BEGIN IMMEDIATE` transaction; on startup, replay ops strictly after the committed SQLite watermark idempotently.
  - *SQLite-primary + external side effects*: write a transactional **outbox** row inside the same `BEGIN IMMEDIATE` commit and drain idempotently with a stable `client_token`.

## 3. Hostile Database & Untrusted Query Checklist

| Threat Vector | Required Control |
| --- | --- |
| Trojan triggers/views calling side-effecting app functions | `SQLITE_DBCONFIG_TRUSTED_SCHEMA = 0` + `PRAGMA trusted_schema=OFF` on open + `SQLITE_DIRECTONLY` / `SQLITE_VTAB_DIRECTONLY` + `SQLITE_PREPARE_FROM_DDL` |
| Corrupted B-tree pages / out-of-bounds cell pointers / OS `mmap` races | `PRAGMA mmap_size=0` (avoid SIGBUS / cross-process page mutation), `PRAGMA cell_size_check=ON`, `SQLITE_DBCONFIG_DEFENSIVE = 1`, `PRAGMA quick_check` pre-query |
| Recursive parser/trigger stack-overflow or VM CPU DoS on untrusted SQL | Lower `sqlite3_limit`: `LIMIT_EXPR_DEPTH=10`, `LIMIT_TRIGGER_DEPTH=10`, `LIMIT_COMPOUND_SELECT=3`, `LIMIT_VDBE_OP`, `LIMIT_ATTACH=0`, `sqlite3_progress_handler` deadline |
