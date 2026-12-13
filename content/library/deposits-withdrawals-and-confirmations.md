---
title: Deposits, withdrawals and confirmations
summary: How moving crypto in and out of an account works, what confirmations are, and where deposits and withdrawals happen on this site.
category: wallets-security
tags: deposit, withdrawal, confirmations, transaction, txid
date: 2026-12-13
featured: false
related_links: Profile wallet|/profile/ ; Exchange|/exchange/ ; Explorer|/explorer/
related_articles: wallets-explained, reading-the-blockchain-explorer, seed-phrases-and-private-keys
sources: masternoder.dk/exchange, masternoder.dk/wallets and masternoder.dk/hosting (live page text, Dec 2026)
---
A **deposit** moves crypto from an outside wallet to an address controlled by a service. A **withdrawal** moves it back out to an address you choose.

## What confirmations are

When you send a transaction, it is first broadcast to the network. It becomes part of a block, and each later block added on top is another **confirmation**. Services usually wait for a number of confirmations before crediting funds, because older transactions are harder to reverse. The Hosting page, for example, says provisioning starts "after enough confirmations".

## On this site

- **Profile wallet:** request a deposit address, submit withdrawals, manage trusted addresses and review transactions.
- **Exchange:** offers deposit addresses and deposit intents for listed assets. MN2 withdrawals stay on Profile → Wallet (on-chain); other coins are withdrawn on the Exchange, where the withdrawal form asks for the account password as a real-money verification step.
- **Explorer:** lets you look up transactions and blocks to see whether a transaction is included.

## A safe routine

1. Choose the correct asset **and** network.
2. Paste the address, then check the beginning and end.
3. Send a small test amount first.
4. Save the transaction ID (txid) so you can look it up if something is delayed.
5. Wait for confirmations instead of sending again.
