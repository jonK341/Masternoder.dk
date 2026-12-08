# mn2-daemon-v1.3.1.1-rpc-warmup.patch

Applies on top of the deployed v1.3.1.0 tree (61caddb + multi-ping + exchange-sporks + compat), after
`mn2-daemon-v1.3.1-exchange-sporks.patch`. Bump `_CLIENT_VERSION_BUILD` to 1 in configure.ac to get v1.3.1.1.

Why: in 61caddb, `CRPCTable::execute` had no warmup gate (`RPCIsInWarmup` was only used by REST). JSON-RPC
calls such as `getblockchaininfo` were dispatched while AppInit2 was still loading the block index/wallet,
hit null chain state and SEGV'd the `bitcoin-httpworker` thread (prod crash loop, 2026-12-08).
With the gate, every RPC returns error -28 (RPC_IN_WARMUP) with the current init status
("Loading block index...", "Loading wallet...", ...) until `SetRPCWarmupFinished()` runs, matching upstream
Bitcoin Core / PIVX. `masternoder2-cli -rpcwait` already handles -28.