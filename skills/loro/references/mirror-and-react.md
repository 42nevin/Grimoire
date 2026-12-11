# Mirror & React (`loro-mirror` / `loro-mirror-react`)

- **Schema**: root `schema({...})` fields must be containers (`LoroMap`, `LoroList`, `LoroMovableList`, `LoroText`); leaves = `schema.String|Number|Boolean|Any` or unsynced `schema.Ignore`. Dynamic maps: `.catchall(v)` or `schema.LoroMapRecord(v)`. Keep `validateUpdates` enabled unless profiled; use `validateSchema(...)` on migrations.
- **Read-only `$cid`**: auto-injected on every mirrored `LoroMap` (= `ContainerID`). Use for React `key` and list `idSelector` (`x => x.$cid`)—**never mutate/persist `$cid` or invent `withCid`**.
- **Hooks**: keep `LoroDoc` stable across renders (`createLoroContext` + `LoroProvider` / `useLoroStore`). Use **`useLoroSelector`** for narrow item reads (avoid `useLoroState` in list items) and **`useLoroAction`** for writes; subscribe to IDs at list level and pass `$cid` down.
