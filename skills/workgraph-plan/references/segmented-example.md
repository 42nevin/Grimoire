# Illustrative Two-Segment Workgraph

Fictional shape showing planner decisions (not a fixed template or node count). Goal `S`: editable surface (Segment 1), then durable recovery (Segment 2).

## 1. Model-Neutral Structure
```text
Clean C0
  |-- standalone-import-prototype (uses C0 seam) -------------\
  `-- editing-foundation A1                                   |
         |-- selection-prototype -----------------------------+--> I1 (real merges)
         `-- input-prototype ---------------------------------/       |
         `--------------------------------------------------> P1 <--/ selective port
                                                               |
                                                      accepted editing C1

Accepted C1 (= P1 checkpoint)
  |-- recovery-fixtures-prototype --------------------------\
  `-- recovery-foundation A2 (omit if C1 already suffices)  +--> I2 (real merges)
         `-- journal-recovery-prototype --------------------/       |
         `-----------------------------------------------> P2 <--/ selective port
                                                            |
                                          recovery + preserved editing acceptance
```

- `P2` starts from `A2` (on `C1`), **not** original `A1` or `I2`, preserving accepted editing.
- Tasks with real prerequisites (`recovery-fixtures-prototype`) may start without waiting for an artificial global barrier.

## 2. Post-Decomposition Model Assignment & Local Packets
- Assign an ordinary input adapter to an economical root and `journal-recovery-prototype` to a stronger frontier reasoning root (crash/WAL ordering requires deeper reasoning)—without changing its `prototype` mission or simplifications.
- Each executor receives only its local `wg-task/1` packet: `selection` gets `A1` + API + approved shortcuts (not this graph); `I2` gets exact merge heads + preserved contributions; `P2` gets clean `A2` + frozen `I2` + protected `C1` editing regressions.
- Partial `I1` checkpoints may feed scoped `P1` slices; a later `I1` snapshot becomes a new input for a later `P1` slice rather than overwriting ported work.
