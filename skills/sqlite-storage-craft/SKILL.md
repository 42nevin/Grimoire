---
name: sqlite-storage-craft
description: "Design, query, migrate, harden SQLite/embedded durable storage: per-connection WAL/FK/timeout pragmas, BEGIN IMMEDIATE transaction locking, WAL checkpoint starvation, 12-step schema migrations, STRICT/FTS5/NGQP query plans, CRDT/dual-store seams, untrusted database defense."
---

# SQLite Storage Craft

Ref: [12-step migrations, FTS5, dual-store seams & untrusted DBs](references/migrations-fts-and-untrusted-dbs.md). Companions: `first-principles-axiomatic-design`, `proof-guided-implementation`, `verification-craft` (`verification-craft/references/harness.md`: crash-VFS & 2-pass $N$-th OOM/I/O loops), `filesystem-and-vfs-craft` (mandatory pair on WAL/SHM sidecar lifetime: `(dev,ino)`/generation swap, close-induced `fcntl` lock loss, `O_EXCL|O_NOFOLLOW`, even alongside QA/harness/solver), `crdt-craft` (CRDT projection seams).

## 1. Per-Connection vs. Persistent Pragmas & Pool Init

- **Database-persistent vs connection-scoped**: `PRAGMA journal_mode=WAL` persists in the DB header (verify returned mode—read-only or no-shm media falls back/fails), **whereas** `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout = <ms>`, `PRAGMA synchronous=NORMAL`, `PRAGMA temp_store=MEMORY`, and `PRAGMA trusted_schema=OFF` reset on **every** `sqlite3_open()`—run them in the connection-pool hook for every reader/writer handle.
- **Durability coupling**: `synchronous=NORMAL` is corruption-safe in **WAL mode** (commits survive app crashes; uncheckpointed tail frames can roll back only on sudden power loss—use `FULL` when power-loss durability is required), **never** in rollback-journal (`DELETE`/`TRUNCATE`/`PERSIST`) mode where `NORMAL` risks DB corruption on power loss.

## 2. Transactions, `BEGIN IMMEDIATE` & WAL Checkpoint Physics

- **Upgrade deadlock trap**: in WAL mode, a default `BEGIN` (`DEFERRED`) transaction that executes a `SELECT` first and later attempts `INSERT`/`UPDATE`/`DELETE` fails **immediately** with `SQLITE_BUSY` if another writer committed or holds the write lock—**ignoring `busy_timeout`** (waiting would violate snapshot isolation). Start every write-capable transaction with **`BEGIN IMMEDIATE`** and keep network I/O or heavy CPU outside the single-writer lock.
- **Same-connection non-isolation**: separate `sqlite3` connections enjoy serializable snapshot isolation (avoid legacy shared-cache mode, where `read_uncommitted` leaks dirty writes), **but interleaved cursors on the same connection have zero isolation**—use separate pooled reader connections or collect rows before mutating.
- **WAL checkpoint starvation**: auto-checkpoint (`~1000` pages / `~4 MB`) neither truncates the WAL file unless `PRAGMA journal_size_limit` is set nor resets the WAL while **any** reader holds an older snapshot. Unfinalized statements or gapless overlapping readers cause unbounded WAL growth and `O(WAL)` read slowdowns—finalize/reset cursors promptly, ensure reader gaps, and run periodic `wal_checkpoint(PASSIVE | RESTART | TRUNCATE)` off UI threads.

## 3. Types (`STRICT`), Query Plans (NGQP) & Schema Evolution

- **`STRICT` tables & exact types**: declare new tables `STRICT` (`INT`, `INTEGER`, `REAL`, `TEXT`, `BLOB`, `ANY`) so flexible affinity never silently stores malformed strings in numeric columns; use integer minor-units for money and uniform UTC epochs or fixed-width ISO-8601 / 16-byte `BLOB`s for time/IDs.
- **Query-plan verification**: check hot queries via `EXPLAIN QUERY PLAN` against populated `sqlite_stat1` (`PRAGMA optimize=0x10002` on open + `PRAGMA optimize` on close/periodic intervals). Avoid production `INDEXED BY` (turns index renames/drops into hard runtime failures—use only in test assertions) and reserve `CROSS JOIN` for intentional join-order pinning.
- **Zero-corruption migrations & dual-store seams**: check minimum runtime and operation restrictions (`ALTER COLUMN … SET/DROP NOT NULL` since 3.53.0). For unsupported changes use **`CREATE TABLE new_X`**, preserving data and dropping/recreating affected views around the swap (**never** rename `X -> old_X` first, and toggle `PRAGMA foreign_keys=OFF/ON` strictly outside transactions). Check FTS5 external-content parity with `'integrity-check', 1` (not index alone); keep FTS5/table triggers and derived projection updates atomic inside one `BEGIN IMMEDIATE` transaction—for log-primary CRDT/blob projections, flush the durable op-log first, update SQLite rows/triggers and the applied frontier/offset watermark together in one `BEGIN IMMEDIATE` transaction, and replay ops strictly after that watermark idempotently on restart (SQLite owns SQL mechanics; [references/migrations-fts-and-untrusted-dbs.md](references/migrations-fts-and-untrusted-dbs.md)).

## 4. Untrusted SQL & Hostile `.sqlite` File Hardening

- **Untrusted SQL**: bind every value (`?` / `:name`), enable `SQLITE_DBCONFIG_DEFENSIVE`, and lower `sqlite3_limit()` (`LIMIT_SQL_LENGTH`, `LIMIT_EXPR_DEPTH`, `LIMIT_TRIGGER_DEPTH <= 10`, `LIMIT_ATTACH = 0`).
- **Untrusted `.sqlite` files**: treat any user-, peer-, or cross-domain-writable DB file as active code (malicious triggers/views/virtual tables can invoke app-registered SQL functions!). Immediately on open: set `sqlite3_db_config(db, SQLITE_DBCONFIG_TRUSTED_SCHEMA, 0, 0)` / `PRAGMA trusted_schema=OFF`, tag custom functions/vtabs `SQLITE_DIRECTONLY` / `SQLITE_VTAB_DIRECTONLY` (and `SQLITE_PREPARE_FROM_DDL` in vtab DDL), disable unused `ENABLE_TRIGGER`/`ENABLE_VIEW`, set `PRAGMA mmap_size=0` + `PRAGMA cell_size_check=ON`, and verify `PRAGMA quick_check` / `integrity_check` before reading data.
