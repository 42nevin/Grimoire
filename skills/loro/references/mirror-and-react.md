# Mirror & React (`loro-mirror` / `loro-mirror-react`)

`loro-mirror` syncs an immutable app-state view with `LoroDoc`: local `setState(...)` emits granular CRDT ops; remote CRDT events patch mirrored state.

## Schema & `$cid`
- Root (`schema({...})`) fields must be Loro containers (`LoroMap`, `LoroList`, `LoroMovableList`, `LoroText`)—put primitives inside containers, not at root.
- Field types: `schema.String`/`Number`/`Boolean`, `schema.Any` (unknown JSON shape), `schema.Ignore` (local-only/derived, unsynced).
- Maps: `schema.LoroMap({...})`, `.catchall(valueSchema)` (known + dynamic keys), `schema.LoroMapRecord(valueSchema)` (homogeneous).
- **Automatic read-only `$cid`**: every mirrored `LoroMap` automatically receives `$cid` matching its Loro `ContainerID`. Use `$cid` as React `key` and list `idSelector` (`(item) => item.$cid`)—**never mutate/persist `$cid` and never invent a `withCid` option**.
- Lists: `LoroList(itemSchema, idSelector?)` and `LoroMovableList(itemSchema, idSelector)` (native drag-and-drop moves).
- Defaults & validation: explicit `defaultValue` wins over built-in defaults; keep `validateUpdates` on (default) unless profiling proves a bottleneck; use `validateSchema(...)` for migrations/debugging.

## React Patterns
- Keep `LoroDoc` stable across renders; wire via `createLoroContext(schema)` + `LoroProvider` or `useLoroStore(...)`.
- Pick the narrowest hook: **`useLoroSelector`** (focused reads; prefer over pulling full state via `useLoroState` in item components), **`useLoroAction`** (writes), `useLoroState` (full state only when needed).
- Subscribe to order at list boundaries, pass `$cid`s down, and reselect item content locally; keep view-only state outside the mirror.
