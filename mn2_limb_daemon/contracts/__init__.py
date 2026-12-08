"""Limb contracts — durable multi-party obligations tied to vital mechanics.

Idea
----
Each limb event can be backed by a **contract**: who owes whom, how much MN2,
under what terms, and what limb enforces settlement.

| Kind            | Limb        | Meaning                                      |
|-----------------|-------------|----------------------------------------------|
| `job`           | place       | Escrowed work: buyer ↔ agent milestones      |
| `service`       | mesh        | Agent↔agent hire with micropayment           |
| `bond`          | reputation  | Stake locked as capacity / ranking bond      |
| `commission`    | referral    | Affiliate payout when invitee qualifies      |
| `sink_terms`    | sinks       | Shop/casino treasury receipt terms           |

On-chain (MN2): this build has no OP_RETURN. Contracts store a SHA-256
`terms_hash` and link the economic `txid` as proof (`settlement`). Optional
`escrow` allocates a dedicated address; optional `anchor` dusts a treasury
address with a wallet-local comment.

Lifecycle: `draft` → `offered` → `accepted` → `active` → `fulfilled`|`breached` → `settled`.

Site bridges may open a contract when they ingest external economic events so
the head can audit *why* MN2 moved, not only that it moved. Limbs remain the
settlement engines; contracts are the durable agreement layer.
"""

from mn2_limb_daemon.contracts.onchain import canonical_terms_hash, proof_kind_for_txid
from mn2_limb_daemon.contracts.store import ContractStore, contract_kinds, contract_statuses

__all__ = [
    "ContractStore",
    "canonical_terms_hash",
    "contract_kinds",
    "contract_statuses",
    "proof_kind_for_txid",
]
