# Integration test against a real conchd

`run.sh` starts a throwaway `conchd` on `127.0.0.1:18089` with a temporary data
directory, provisions an operator, two DMs (`alice`, `bob`), a player (`carol`) and the
bot's agent (`gm`) with a narrow manifest, then drives conch-rpg (mock model) through:

1. refusal while a non-DM (the operator) is in the DM channel;
2. two DMs + AI proposal → approval → canon, with thread replies;
3. a thread follow-up without a mention;
4. restart: no duplicate replies, memory recalled;
5. the secrets barrier in a player channel; no live `@` in replies.

```sh
CONCH_BIN_DIR=/path/to/dir/with/conchd-and-conch scripts/integration/run.sh
```

It is not part of CI (it needs Conch binaries); run it when the Conch contract may have
changed. Never point it at a real server.
