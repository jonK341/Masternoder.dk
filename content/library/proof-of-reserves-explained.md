---
title: Proof of reserves explained
summary: What proof of reserves means, and how the Reserves tab compares assets held with user balances.
category: using-the-site
tags: reserves, proof of reserves, transparency, custody, liabilities
date: 2026-12-13
featured: false
related_links: Reserves tab|/explorer/?tab=reserves ; Wallets|/wallets/
related_articles: wallets-explained, reading-the-blockchain-explorer, risk-and-scam-awareness
sources: masternoder.dk/explorer (Reserves tab text, Dec 2026)
---
When a platform holds crypto on behalf of users, users have to trust that the platform really holds what it says. **Proof of reserves** is a way to show the assets held and compare them with what users are owed.

## How the site describes it

The Reserves tab on the Explorer explains its terms:

- **"Assets"** are MN2 held in the custodial daemon wallet plus the stabilization reserve.
- **"Liabilities"** are the sum of every user's in-app MN2.

If assets are at least as large as liabilities, the platform holds enough MN2 to cover user balances at that moment.

## What proof of reserves does and does not show

- It shows a snapshot of holdings compared with balances.
- It does not by itself prove who controls the keys, and it says nothing about future prices.
- It is most useful when it is published regularly and can be checked on-chain.

## Why it matters to you

If you keep funds in a custodial wallet, reserves are one of the few checks you can make yourself. Combine it with good personal security: see [Seed phrases and private keys](/library/seed-phrases-and-private-keys).
