# Reusable components

The pieces of a k4Opt study are deliberately separate, so that each can be written once and
reused by others:

| Component | Reused as |
| --- | --- |
| **Evaluators** | the same measurement for another detector or study, through its settings and collections |
| **Samples** | the same particle samples in many problems, with `!include` |
| **Parameter definitions** | the same quantity bound to the same geometry values, with `!include` |
| **Problems** | many studies of the same question |
| **Strategies** | the same search method for any study |
| **Studies** | a reference result, reproduced or extended by others |

An evaluator written for one detector serves another when the problem gives it what is specific to
a detector (the names of the collections; cell ID fields and numbers of layers as settings) rather
than its code, and when its documentation says what it assumes of the detector.

[k4OptHub](../hub/index.md) collects such components for the FCC detector
concepts, reviewed for their physics and their code, so that groups can build on each other's
measurements instead of rewriting them. Contributing to it is described in its
[contribution guide](../hub/contribute/index.md).
