# Workspaces and includes

## The workspace root

Every path a problem or study names (an included fragment, an evaluator, a strategy, an event
file) is relative to its **workspace root**, never to the current directory. The root is the
nearest directory above the file that contains an empty file named `.k4opt-root`, or the file's
own directory if there is none. `k4opt init` makes a new workspace with one small study
([Adapt a study](../getting-started/adapt.md#start-your-own-workspace)).

```text
examples/workspace/
├── .k4opt-root
├── evaluators/        calo_photon.py, pfo_pi0.py, ...
├── parameters/cld/    fragments of problems
├── samples/           pi0.yaml
├── problems/          cld-ecal-granularity.yaml, cld-pi0.yaml, ...
├── strategies/        compass.py, evolution.py
└── studies/           cld-ecal-cell-size-scan.yaml, cld-pi0-grid.yaml, ...
```

From any file in this tree, `evaluators/calo_photon.py` means the same file. Paths may not use
`..`. Data (event files, reconstruction directories, files in an evaluator's settings) may also be
absolute, or start with `~` or `$VARIABLE`. A workspace can be moved: neither its location nor the marker is
part of what is recorded.

## `!include` and `!join`

`!include PATH` stands for the content of a file. `!join [A, B, ...]` concatenates lists, or puts
mappings side by side (a key in two of them is an error):

```yaml
parameters: !join
  - !include parameters/cld/geometry.yaml
  - !include parameters/cld/pandora.yaml
samples: !include samples/pi0.yaml
```

Nothing is merged deeper or overridden, and YAML merge keys (`<<:`) are refused. Errors name the
file and line, and the chain of includes. To see the composed result:

```bash
k4opt problem resolve examples/workspace/problems/cld-pi0.yaml
```

Strategy settings can come from a file too: `settings: !include strategies/compass.yaml`.
