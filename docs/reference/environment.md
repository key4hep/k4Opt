# Environment

k4opt runs inside the Key4hep stack, which `source setup.sh` sets up ([Installation](../getting-started/installation.md)).

| Variable | Meaning |
| --- | --- |
| `K4GEO` | The installed k4geo tree. Problem geometries are relative to it. Set by the stack. |
| `KEY4HEP_STACK` | The active stack. Recorded with every run; a study resumes only on the same software. |
| `K4OPT_DASHBOARD_DATA` | The publication the dashboard shows: a directory or an HTTP(S) URL. |
| `NO_COLOR` | Turns colored terminal output off. |

Environment variables can be used in data paths of a problem (`$CLDCONFIG/share/CLDConfig`).

k4opt records the software of every run: the stack's build, the system, and a hash of every
environment variable that can affect a result. `k4opt software show` prints what it sees in the
current shell, and the id a study made there would record.
