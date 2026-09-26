# Illustrative two-segment workgraph

This is a fictional example, not an execution plan, model benchmark, fixed
node count, or set of Git SHAs. It illustrates decisions the planner must make.

Suppose S asks for an editable surface followed by durable recovery. Deliver useful
editing before undertaking the full recovery segment.

## First define the work, without models

```text
Clean product C0
  |-- standalone-import-prototype ---------------------------\
  `-- editing-foundation A1                                  |
         |-- selection-prototype -----------------------------+--> I1 (real merges)
         `-- input-prototype ---------------------------------/       |
         `--------------------------------------------------> P1 <--/ selective port
                                                               |
                                                      accepted editing C1
```

A1 provides an actual editing path and stable identity/input contracts.
The import prototype can use C0's existing import seam. Selection and input need
a released A1 commit. I1 retains and composes all three contributions. P1 starts
from A1, reads a frozen I1, and delivers its assigned editing requirements.

Now define a second segment, not just I1's next batch:

```text
Accepted editing C1 (= accepted P1 checkpoint)
  |-- recovery-fixtures-prototype ------------------------\
  `-- recovery-foundation A2                               +--> I2 (real merges)
         `-- journal-recovery-prototype -------------------/       |
         `-----------------------------------------------> P2 <--/ selective port
                                                            |
                                         recovery + preserved editing acceptance
```

A2 starts from C1 and releases the necessary durable contract. Its own running proof
must exercise that contract. P2 starts from A2, not from original A1 or I2, so accepted
editing is preserved. I2 has two prototype inputs, not the three of I1. If C1 already
contained the necessary durable foundation, reuse it and omit A2 rather than adding
ceremony. The recovery fixture work may begin as soon as its actual inputs exist;
it need not wait for unrelated first-segment tasks by a global barrier.

## Only then assign models

After examining complexity and actual capability, the planner could assign an
ordinary input adapter to an economical root and the **journal-recovery prototype**
to Astra or Sol because crash ordering requires stronger independent reasoning.
That does not turn the prototype into productization. Its scope and permitted
simplifications remain prototype-specific. These names illustrate possible
assignments, not performance claims or defaults.

## Release local packets

The selection executor sees its mission, A1 commit, relevant S clauses, actual
selection API, approved shortcuts, writable scope, and checks. It does not read
this graph or decide whether recovery should be a separate segment.

The I2 executor sees exact merge heads, preserved contributions, limitations and
composition checks. It is not asked to salvage favorite pieces.

The P2 executor sees its clean A2 start, frozen I2, current recovery requirements,
and protected C1 editing behavior. It can adapt or replace source implementations,
but cannot forget editing because it belongs to an earlier segment.

## Checkpoints inside a segment

I1 may publish a checked partial snapshot after its first two inputs. The planner
may release a correspondingly scoped P1 slice, explicitly naming the missing import
contribution. A later I1 snapshot is a new input to a later P1 slice, not permission
to overwrite work already ported. Neither event creates a new product segment by
itself. Conversely, the second segment can require new architecture, changed
contracts, and fresh prototypes; it is not obliged to reuse all of I1's source code.
