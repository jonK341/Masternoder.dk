---
title: Reading the blockchain explorer
summary: How to use the MN2 Explorer to check blocks, transactions, masternodes, supply and reserves yourself.
category: using-the-site
tags: explorer, blocks, transactions, supply, transparency
date: 2026-12-13
featured: false
related_links: MN2 Explorer|/explorer/ ; Reserves tab|/explorer/?tab=reserves ; Market tab|/explorer/?tab=market
related_articles: blockchain-basics, proof-of-reserves-explained, deposits-withdrawals-and-confirmations
sources: masternoder.dk/explorer (live page text, Dec 2026)
---
A **block explorer** is a website that reads the blockchain and shows it in a readable form. It lets you verify things yourself instead of taking someone's word for it.

## What the MN2 Explorer shows

The Explorer describes itself as the place for "explorer, staking, masternode hosting, reserves, and P2P market". Its tabs include Explorer, Staking, Leaderboard, Teams, Reserves, Masternodes and Market.

On the overview you can find:

- **Network stats** for the MasterNoder2 network.
- **Latest blocks**, with height, age, transaction count and size.
- **Masternodes**, with rank, address, status and active time.
- **Money supply** reported by the daemon.
- **The staking pool**, with total staked and estimated APR.
- **Search**, to look up a block, transaction or address.

## Useful checks

1. **Did my transaction arrive?** Search for the txid and see if it is in a block.
2. **Is a masternode online?** Look at its status and active time.
3. **What backs user balances?** Open the Reserves tab; see [Proof of reserves explained](/library/proof-of-reserves-explained).

The page notes that on-site links use the Chainz explorer and that stats come from the daemon with Chainz as a fallback.
