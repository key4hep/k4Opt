# Environment

k4opt runs inside the Key4hep stack, which `source setup.sh` sets up ([Installation](../getting-started/installation.md)).

| Variable | Meaning |
| --- | --- |
| `K4GEO` | The installed k4geo tree. Problem geometries are relative to it. Set by the stack. |
| `KEY4HEP_STACK` | The active stack. Recorded with every run; a study resumes only on the same software. |
| `K4OPT_DASHBOARD_DATA` | The publication the dashboard shows: a directory or an HTTP(S) URL. |
| `NO_COLOR` | Turns colored terminal output off. |
| `XDG_CONFIG_HOME` | Where `k4opt/profiles.yaml` is read from ([execution profiles](profiles.md)) and `k4opt/kerberos` is, the key of [`k4opt auth setup`](cli.md#k4opt-auth). Default `~/.config`. |
| `K4OPT_PROFILES` | A profiles file to read instead. |
| `K4OPT_UNDER_RECIPE`, `K4OPT_LAUNCH` | Set by k4opt in that restarted process; not for you to set. |
| `K4OPT_KERBEROS` | Set by k4opt for a study whose Kerberos ticket it keeps valid; not for you to set. |

Environment variables can be used in data paths of a problem (`$CLDCONFIG/share/CLDConfig`).

k4opt records the software of every run: the stack's build, the system, and a hash of every
environment variable that can affect a result. `k4opt software show` prints what it sees in the
current shell, and the id a study made there would record.

Credentials are never part of it, nor recorded anywhere: `KRB5CCNAME`, `X509_USER_PROXY`,
`X509_USER_CERT`, `X509_USER_KEY`, `BEARER_TOKEN`, `BEARER_TOKEN_FILE`, `K4OPT_KERBEROS`, and any variable whose name
ends in a word like `TOKEN`, `PASSWORD`, `SECRET` or `API_KEY`. Every other variable counts,
including thread settings such as `OMP_NUM_THREADS`: two shells that differ in one run different
software.
