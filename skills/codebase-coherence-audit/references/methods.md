# Coherence Audit Method Callers

Canonical pattern references backing `codebase-coherence-audit`:
- **Parnas** (*Information Hiding*): encapsulate volatile design decisions behind one owner boundary.
- **Hunt & Thomas** (*DRY*): single authoritative representation of domain knowledge—never merge coincidentally similar code with distinct lifecycles.
- **Sato / Fowler** (*Parallel Change*): `Expand -> Migrate -> Contract` (incomplete without contraction/retirement).
- **Fowler** (*Code Smells*): heuristic leads requiring disproof against platform/compat/safety obligations before action.
- **Tornhill** (*Logical Coupling*): Git co-change flags hidden cross-module dependencies as investigative leads, not proof of defect.
