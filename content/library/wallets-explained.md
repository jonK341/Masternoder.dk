---
title: Crypto wallets explained
summary: What a wallet really stores, the difference between custodial and self-custody wallets, and how wallets work on masternoder.dk.
category: wallets-security
tags: wallet, keys, custody, deposit, withdraw, address
date: 2026-12-13
featured: true
related_links: Wallets|/wallets/ ; Profile wallet|/profile/ ; Exchange deposit & withdraw|/exchange/
related_articles: seed-phrases-and-private-keys, deposits-withdrawals-and-confirmations, risk-and-scam-awareness
sources: masternoder.dk/wallets and masternoder.dk/exchange (live page text, Dec 2026)
---
A crypto wallet does not really "hold" coins. Coins live as records on the blockchain. A wallet holds the **keys** that prove you are allowed to spend the coins recorded at an address.

## Two kinds of wallets

- **Self-custody wallet:** you hold the private keys yourself, usually backed up as a seed phrase. Only you can move the funds, and only you are responsible if the backup is lost.
- **Custodial wallet:** a service holds the keys and keeps an account balance for you. This is convenient, but you rely on the service to safeguard the funds and honour withdrawals.

## Wallets on masternoder.dk

The Wallets page describes the site's setup as "on-chain MN2 plus custodial balances for every tradeable exchange coin". In practice:

- Your **profile wallet** is where you request a deposit address, submit withdrawals, manage trusted addresses and review wallet transactions.
- The same MN2 balance is used across the shop, exchange, hosting and other site features.
- On the Exchange, MN2 withdrawals are handled from **Profile → Wallet** (on-chain), while other coins are withdrawn from the Exchange.

## Good habits

1. Check which type of wallet you are using before sending funds.
2. Copy addresses carefully and compare the first and last characters.
3. Send a small test amount first when using a new address.
4. Keep recovery information offline. See [Seed phrases and private keys](/library/seed-phrases-and-private-keys).
