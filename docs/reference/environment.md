# Environment

`source setup.sh` sets up Key4hep and k4opt ([Installation](../getting-started/installation.md)).

| Variable | Meaning |
| --- | --- |
| `K4GEO` | The installed k4geo. The compact file of a study is relative to it. Set by Key4hep. |
| `KEY4HEP_STACK` | The Key4hep build. Recorded with every study, which goes on only with the same software. |
| `NO_COLOR` | Turns colors in the terminal off. |
| `XDG_CONFIG_HOME` | Where `k4opt/profiles.yaml` is read from ([execution profiles](profiles.md)), and where [`k4opt auth setup`](../guides/large-studies.md#keep-your-kerberos-ticket-valid) keeps its key. Default `~/.config`. |
| `K4OPT_PROFILES` | A profiles file to read instead. |

Paths in a study can start with a variable (`$CLDCONFIG/share/CLDConfig`).

`k4opt software show` prints the software of the current shell, and an id: two shells with the same id run the same
software. Every variable that can change a result counts, including `OMP_NUM_THREADS`.

Not recorded, and not passed on to batch jobs:

- credentials: `KRB5CCNAME`, `X509_USER_PROXY`, `X509_USER_CERT`, `X509_USER_KEY`, `BEARER_TOKEN`,
  `BEARER_TOKEN_FILE`, and any variable whose name ends in a word like `TOKEN`, `PASSWORD`, `SECRET` or `API_KEY`;
- variables of the terminal, such as `TMUX`, `EDITOR` and `LS_COLORS`.
