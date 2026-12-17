# 12-Step Schema Migrations, FTS5, Dual-Store Seams & Hostile-DB Hardening

## 1. Exact 12-Step Table Rebuild Procedure (`lang_altertable`)

Never `ALTER TABLE X RENAME TO old_X` before creating the replacement table: SQLite (`>= 3.25/3.26`) rewrites triggers, views, and foreign-key references pointing at `X` to `old_X`, corrupting schema links when `old_X` is dropped. Also note `PRAGMA foreign_keys=OFF/ON` is a silent **no-op** inside an active transaction:

1. Verify no transaction is active; execute `PRAGMA foreign_keys=OFF;`.
2. `BEGIN IMMEDIATE;`
3. Snapshot dependent objects: `SELECT type, name, sql FROM sqlite_schema WHERE tbl_name = 'X' AND sql IS NOT NULL;` (plus views referencing `X`).
4. `CREATE TABLE new_X (...) STRICT;` with the revised schema.
5. `INSERT INTO new_X (col1, ...) SELECT col1, ... FROM X;`
6. `DROP TABLE X;`
7. `ALTER TABLE new_X RENAME TO X;`
8. Recreate indexes, triggers, and updated views saved in Step 3.
9. Run `PRAGMA foreign_key_check;`—**if any row returns, `ROLLBACK` and abort**.
10. Advance schema version (`PRAGMA user_version = <N>` or migration ledger row) inside the same transaction.
11. `COMMIT;`
12. `PRAGMA foreign_keys=ON;` and run `PRAGMA optimize;`.

For multi-version or local-first rolling upgrades, use **expand → migrate/backfill in bounded `BEGIN IMMEDIATE` batches → contract**, rejecting DB files whose format version exceeds the binary's supported ceiling rather than mutating unknown future schemas.

## 2. FTS5 External-Content & Crash-Consistent Dual-Store Projections

- **FTS5 external content (`CREATE VIRTUAL TABLE docs_fts USING fts5(title, body, content='docs', content_rowid='id')`)**:
  - FTS5 reads raw column text from `docs`, so deleting or updating `docs` without feeding the **exact pre-update values** to FTS5 corrupts inverted lists (`SQLITE_CORRUPT_VTAB`).
  - Wire `AFTER INSERT`, `AFTER DELETE`, and `AFTER UPDATE` triggers on `docs` using the `'delete'` command:
    `INSERT INTO docs_fts(docs_fts, rowid, title, body) VALUES('delete', old.id, old.title, old.body);`
  - Audit index parity with `INSERT INTO docs_fts(docs_fts) VALUES('integrity-check');` (and repair via `'rebuild'`).
- **Dual-store / CRDT / blob seams**: never dual-write an external blob/CRDT store and SQLite without an atomic ordering contract:
  - *Log-primary (e.g., append-only CRDT/event store + SQLite index)*: durably flush the authoritative op-log first, then update SQLite rows **and** the applied frontier/offset watermark in one `BEGIN IMMEDIATE` transaction; on startup, replay ops strictly after the committed SQLite watermark idempotently.
  - *SQLite-primary + external side effects*: write a transactional **outbox** row inside the same `BEGIN IMMEDIATE` commit and drain idempotently with a stable `client_token`.

## 3. Hostile Database & Untrusted Query Checklist

| Threat Vector | Required Control |
| --- | --- |
| Trojan triggers/views calling side-effecting app functions | `SQLITE_DBCONFIG_TRUSTED_SCHEMA = 0` + `PRAGMA trusted_schema=OFF` on open + `SQLITE_DIRECTONLY` / `SQLITE_VTAB_DIRECTONLY` + `SQLITE_PREPARE_FROM_DDL` |
| Corrupted B-tree pages / out-of-bounds cell pointers / OS `mmap` races | `PRAGMA mmap_size=0` (avoid SIGBUS / cross-process page mutation), `PRAGMA cell_size_check=ON`, `SQLITE_DBCONFIG_DEFENSIVE = 1`, `PRAGMA quick_check` pre-query |
| Recursive parser/trigger stack-overflow or VM CPU DoS on untrusted SQL | Lower `sqlite3_limit`: `LIMIT_EXPR_DEPTH=10`, `LIMIT_TRIGGER_DEPTH=10`, `LIMIT_COMPOUND_SELECT=3`, `LIMIT_VDBE_OP`, `LIMIT_ATTACH=0`, `sqlite3_progress_handler` deadline |
