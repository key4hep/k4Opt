# Environment

k4opt runs inside the Key4hep stack, which `source setup.sh` sets up ([Installation](../getting-started/installation.md)).

| Variable | Meaning |
| --- | --- |
| `K4GEO` | The installed k4geo tree. Problem geometries are relative to it. Set by the stack. |
| `KEY4HEP_STACK` | The active stack. Recorded with every run; a study resumes only on the same software. |
| `NO_COLOR` | Turns colored terminal output off. |
| `XDG_CONFIG_HOME` | Where `k4opt/profiles.yaml` is read from ([execution profiles](profiles.md)), and where [`k4opt auth setup`](../guides/large-studies.md#keep-your-kerberos-ticket-valid) keeps its key. Default `~/.config`. |
| `K4OPT_PROFILES` | A profiles file to read instead. |

Environment variables can be used in data paths of a problem (`$CLDCONFIG/share/CLDConfig`).

k4opt records the software of every run: the stack's build, the system, and a hash of every
environment variable that can affect a result. `k4opt software show` prints what it sees in the
current shell, and the id a study made there would record.

Credentials are never part of it, nor recorded anywhere: `KRB5CCNAME`, `X509_USER_PROXY`,
`X509_USER_CERT`, `X509_USER_KEY`, `BEARER_TOKEN`, `BEARER_TOKEN_FILE`, and any variable whose name
ends in a word like `TOKEN`, `PASSWORD`, `SECRET` or `API_KEY`. Every other variable counts,
including thread settings such as `OMP_NUM_THREADS`: two shells that differ in one run different
software.

Variables of the terminal are the exception: `TMUX`, `TERM_PROGRAM`, `EDITOR`, `PAGER`, `LS_COLORS`,
the shell's history and mail settings and the like. k4opt does not pass them on to `ddsim`, `k4run`
or an evaluator that runs in a worker process, so you can resume a study from any terminal. An
evaluator that runs in k4opt's own process can still see them, so its result should not depend on
one.
