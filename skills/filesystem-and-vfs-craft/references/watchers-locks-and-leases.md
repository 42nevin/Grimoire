# Watchers, File Locks & Generation-Fenced FD Leases

## 1. Cross-Platform File-Watcher Failure Matrix

| Hazard | Platform / API | Observable Symptom | Structural Remedy |
| --- | --- | --- | --- |
| Atomic editor save (`write .tmp -> rename`) | `inotify` / `kqueue` per-file watch | Watcher stops firing after first save | Watch **parent directory**; resolve target by filename -> `stat` `(dev, ino)` on each dirty event |
| Queue overflow / coalesced storm | `FSEvents` (`MustScanSubDirs`, `KernelDropped`), `inotify` (`IN_Q_OVERFLOW`), Windows (`ERROR_NOTIFY_ENUM_DIR`) | Silent missed creates/deletes during `git checkout` or build bursts | Treat overflow flag as mandatory **subtree recrawl** against persisted `(path, dev, ino, size, mtime_ns)` table |
| Unpaired rename cookies | `inotify` `IN_MOVED_FROM` / `IN_MOVED_TO` | Move across watched/unwatched boundary or buffer split loses `TO` or `FROM` | Expire unmatched `FROM` cookies into `delete + rescan` and unmatched `TO` into `create/crawl` |
| Out-of-order post-flush delivery | macOS `FSEvents` (`FSEventStreamFlushSync` + cookie) | Events from prior `git checkout` arrive *after* cookie & sync flush return | Gate `caught-up` state on a bounded quiescence window (`settle_period`, `settle_timeout`) + target `stat` |
| Cookie found by crawl instead of notify | Linux `inotify` recursive dir crawl | Query answers early before sibling dir notifications drain | Mark sync cookie satisfied **only** on direct OS notification (except initial/full recrawl); keep cookie dir un-ignored |
| Case-only rename (`a.md` -> `A.md`) | Case-insensitive APFS / HFS+ / NTFS | Both `a.md` and `A.md` reported; naive handler deletes live file entry | Check `lstat` `(dev, ino)` / `FileId`; update stored display casing when file-ID matches |
| NFD vs NFC filename bytes | Normalization-insensitive lookup vs byte comparisons across volumes, SQLite or Git | `café.md` (`e + U+0301`) misses `café.md` (`U+00E9`) in DB or cross-OS sync | Index by canonical NFC key + store exact OS path bytes for syscalls; flag NFC-colliding siblings |
| Remote / virtual mounts | NFS, SMB, FUSE, Docker/VM bind mounts | Zero kernel events emitted when host/peer mutates files | Probe `statfs` (`f_type` / `MNT_LOCAL`) and fall back to bounded interval stat/manifest polling |

## 2. File-Locking Semantics Comparison

| Mechanism | Lock Owner | Survives `dup()` / Fork? | Same-Process Second `open()+close()` Hazard | Cross-OS Notes |
| --- | --- | --- | --- | --- |
| POSIX `fcntl(F_SETLK)` | `(pid, inode)` | Dropped on `fork`; shared across all FDs in `pid` | **FATAL**: closing *any* FD to that inode in `pid` drops **all** locks immediately | Portable POSIX, safe **only** on a dedicated `.lock` file opened once per process |
| Linux `fcntl(F_OFD_SETLK)` | Open file description (kernel `struct file`) | Inherited across `dup`/`fork` until all duped FDs close | **Safe**: independent `open()+close()` does not drop lock | Linux `3.15+` only (not macOS/BSD) |
| BSD / Linux `flock()` | Open file description | Inherited across `dup`/`fork` (always pass `O_CLOEXEC`!) | **Safe**: independent `open()+close()` does not drop lock | Whole-file only; unreliable/emulated differently on older NFS mounts |
| Windows `LockFileEx` / Share modes | File `HANDLE` | Per-handle | Mandatory (not advisory!); default `FILE_SHARE_READ | FILE_SHARE_WRITE` omits `FILE_SHARE_DELETE`, blocking POSIX-style rename-over-open-file | Pass `FILE_SHARE_DELETE` on readers if atomic `ReplaceFileW`/rename-over is needed |

## 3. Generation-Fenced FD Lease Lifecycle

When handing file handles across threads, async tasks, or sandboxed XPC / `.appex` workers:
1. **Acquire**: mint `(lease_id, generation = epoch.fetch_add(1) + 1, fd)` with `O_CLOEXEC`; register active lease in an owner table.
2. **Use**: every I/O chunk or decoded output checks `lease.generation == active_generation` before committing results; mismatch drops work cleanly without touching superseded paths.
3. **Revoke / Switch / Shutdown**: advance `active_generation`, cancel pending async reads, wait on or fence active workers, call `close(fd)` **deterministically**, and assert `open_lease_count == 0` in tests (`lsof -p` / `/proc/self/fd` delta check).
