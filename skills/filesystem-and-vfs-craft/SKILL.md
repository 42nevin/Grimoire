---
name: filesystem-and-vfs-craft
description: "Design and audit cross-platform filesystem, file-watcher, atomic-durability, file-locking, and cross-process FD lease code across macOS (APFS), Linux (VFS/ext4), and Windows (NTFS)."
---

# Filesystem and VFS Craft

Ref: [Watcher synchronization, locks & FD lease state machines](references/watchers-locks-and-leases.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `sqlite-storage-craft`, `apple-workflow`.

## 1. Watcher Physics: Dirty-Subtree Hints, Not Event Streams

- **Lossy coalesced hints + inode replacement**: OS watchers (`FSEvents`, `inotify`, `fanotify`, `kqueue`, `ReadDirectoryChangesW`) coalesce, reorder, and drop events under load, and editors routinely save via `write-temp -> rename` (replacing the target's `inode` and silently killing per-file `inotify`/`kqueue` watches on the old inode). **Always watch parent directories**, treat notifications solely as **dirty-subtree hints**, recrawl affected subtrees on overflow/rescan flags (`MustScanSubDirs`, `KernelDropped`, `IN_Q_OVERFLOW`, root rename/delete), and reconcile against a snapshot keyed by `(dev, ino)` + `(size, mtime_ns, content_stamp)`.
- **Abstract clock cursors & query-sync cookies**: drive incremental `since` queries with monotonic **abstract clock IDs** (`c:<instance>:<seq>`), never wall-clock `mtime >= last_ts` (racy within filesystem timestamp granularity and NTP skew).
  - *Linux (`inotify`)*: a unique sync cookie file written under lock establishes happens-before ordering **only** when observed directly via an OS notification event (never via an incidental recursive crawl; never place the cookie folder inside user-ignored paths).
  - *macOS (`FSEvents`)*: under heavy churn (e.g., `git checkout`), `FSEvents` can deliver pre-query events **after** both a cookie event and `FSEventStreamFlushSync` return—require a bounded **quiescence settle window** (`settle_period` / `settle_timeout`) plus directory `stat` reconciliation.
  - *Network / virtual mounts*: kernel notifications do **not** cross NFS, SMB, FUSE, or VM host-shared mounts reliably—detect non-local filesystems and switch to bounded stat polling or explicit invalidation.

## 2. Path Identity, Unicode NFD/NFC & Case-Folding Traps

- **NFD vs. NFC**: APFS can preserve both input spellings while treating them as equivalent for lookup. Byte-sensitive volumes, databases and sync peers may distinguish them; do not infer normalization from OS or keyboard. Keep exact raw OS paths (`OsString`/bytes) for syscalls. For canonical matching use a separate NFC key and surface same-directory collisions before merging or overwriting.
- **Case-insensitive aliasing (`foo.txt` → `FOO.txt`)**: default macOS APFS and Windows NTFS are case-preserving but case-insensitive—a case-only rename can emit `FOO.txt` created + `foo.txt` modified/aliased on the **same `(dev, ino)` / `FileId`**. Reconcile by file-ID (`stat` `(dev, ino)`) before deleting index entries for the old spelling, and stage portable case-only renames via an intermediate temp name.

## 3. Crash-Safe Atomic Replace, CoW Clones & Safe Traversal

- **Atomic replace sequence**: create temp/sidecar files exclusively in the **same target directory** with `O_EXCL|O_NOFOLLOW` (same mount, avoids `EXDEV`/symlink clobber) → write all bytes → `fsync(temp_fd)` (`fcntl(F_FULLFSYNC)` on macOS for power-loss durability) → `rename(temp, dest)` → **`fsync(parent_dir_fd)`**. On Windows, retry `ReplaceFileW` / `MoveFileExW(MOVEFILE_REPLACE_EXISTING)` sharing violations when readers hold open handles. Pair `sqlite-storage-craft` on WAL/SHM sidecar lifetime changes even alongside QA, harness, or solver.
- **CoW clones (`clonefile` / `FICLONE`) vs. hardlinks**: APFS `clonefile` and Linux `ioctl(FICLONE)` share data extents copy-on-write with **independent inodes/metadata** (~2 ms snapshots); hardlinks share **one inode**, so in-place writes/`chmod` mutate all links—never mutate potentially hardlinked artifacts in place (`unlink` or `rename` fresh temp).
- **Symlink-safe traversal**: anchor directory walks with `openat` + `O_NOFOLLOW` + `O_CLOEXEC`, validate `realpath` containment at external boundaries, and track active ancestor `(dev, ino)` pairs to break symlink loops.

## 4. File Locking & Cross-Process FD Lease Fencing

- **The POSIX `fcntl(F_SETLK)` footgun**: POSIX `fcntl` record locks belong to **`(pid, inode)`**, not the FD—**closing ANY FD to that inode in the same process silently releases ALL `fcntl` locks on the file**. Use Linux `F_OFD_SETLK` or whole-file `flock` on a dedicated, unaliased `.lock` FD with `O_CLOEXEC`. Check on demand via `ast-grep scan --rule skills/filesystem-and-vfs-craft/assets/sg-rules.yml <target>` ([assets/sg-rules.yml](assets/sg-rules.yml)) (`fcntl(F_SETLK/F_SETLKW)`, Python `fcntl.lockf`, C `open`/`openat` missing `O_CLOEXEC`; warning hits exit `0`—inspect stdout/JSON; if `ast-grep` is unavailable, report unavailable—never claim clean).
- **Generation-fenced FD leases**: wrap cross-thread/process/XPC/`.appex` FDs (`RawFd`/`FileHandle`/`GFileInputStream`) in a single-owner lease stamped with monotonic **`generation: u64`**. On switch/revoke/unmount: increment `generation` first, reject stale in-flight reads/writes, and **deterministically `close()`** immediately (never defer release to GC/finalizers or leak FDs across `exec` without `O_CLOEXEC`).
