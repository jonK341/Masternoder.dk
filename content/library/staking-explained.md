---
title: Staking MN2 explained
summary: How staking works in general, how the MN2 staking pool works on this site, and why staking rewards are variable.
category: staking
tags: staking, apr, rewards, pool, proof-of-stake
date: 2026-12-13
featured: false
related_links: Staking tab in Explorer|/explorer/?tab=staking ; Staking leaderboard|/explorer/?tab=leaderboard ; Staking teams|/explorer/?tab=teams
related_articles: proof-of-stake-vs-proof-of-work, masternodes-explained, risk-and-scam-awareness
sources: masternoder.dk/explorer (live page text) ; backend/services/mn2_staking_service.py (repository) ; MasterNoder2 White Paper, section 5
---
**Staking** means committing coins to support a network, or to a platform's staking program, in return for rewards. In proof-of-stake networks, stakers help decide which blocks are accepted.

## Staking on masternoder.dk

The MN2 staking service on this site is **custodial**: you move MN2 from your in-app balance into a staked balance, and you can unstake it again. The Explorer shows the staking pool's total staked amount, an estimated pool APR, and the pool's share of supply.

Key points to understand:

- **Rewards are variable.** The Explorer states: "Rewards are variable and not guaranteed."
- **APR is an estimate.** APR means annual percentage rate. An estimated APR describes a rate at a moment in time; it is not a promise of future returns.
- **Staking is one half of the reward split.** The white paper splits incentives 50% for staking and 50% for masternodes.

## Staking vs running a masternode

| | Staking | Masternode |
|---|---|---|
| Typical requirement | No fixed large collateral | A fixed collateral (5,000 MN2 per MN2 masternode) |
| Effort | Low | Needs an always-online server, or hosting |
| Where to look | Explorer → Staking tab | Explorer → Masternodes, Hosting page |

## Before you stake anywhere

- Read the terms, especially lock-up periods and unstaking rules.
- Understand that rewards paid in the same coin fall in value if the coin's price falls.
- Never stake through a link sent by a stranger. See [Risk and scam awareness](/library/risk-and-scam-awareness).
