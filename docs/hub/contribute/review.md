# Review

Every contribution is reviewed for its **physics** and its **code**.

- **Physics**: ask someone working on the detector concerned. They check the question, the design
  family, what is measured and how it was validated, and whether the README states the
  assumptions and limitations.
- **Code**: evaluators are checked for reuse (detector specifics as settings), failure reporting,
  and tests with known answers.

A study can be merged before its full scan has run, as long as its README states how far it is.
Results are added to the README when the scan has run.

## Keeping studies runnable

The repository pins the k4opt version its studies are validated with (`requirements.txt`) and runs
them on Key4hep's current nightly build, which changes every night. When the pin moves, and every
night, CI checks every problem and study against the new versions, and the commands of the k4OptHub
pages of this documentation against the pinned k4opt; a study that no longer runs, or whose
geometry changed, is updated or marked in its README. Results of a different geometry version are a separate study.
