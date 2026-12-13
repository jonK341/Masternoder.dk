---
title: Blockchain basics
summary: Blocks, hashes, transactions and addresses explained in everyday language.
category: crypto-concepts
tags: blockchain, block, hash, transaction, address, sha-256
date: 2026-12-13
featured: false
related_links: MN2 Explorer|/explorer/ ; Latest blocks|/explorer/
related_articles: proof-of-stake-vs-proof-of-work, reading-the-blockchain-explorer, what-is-mn2
sources: MasterNoder2 White Paper, section 3 (SHA-256 overview) ; general blockchain concepts
---
A **blockchain** is a shared record of transactions that many computers keep in sync. Instead of one company holding the master copy, the network agrees on one history.

## Blocks

Transactions are grouped into **blocks**. Each block refers to the block before it, forming a chain. If someone tried to change an old block, every later block would stop matching, which makes tampering easy to detect.

## Hashes

A **hash function** turns any input into a fixed-length fingerprint. The white paper describes SHA-256, which "produces a fixed size 256-bit hash value from input data, regardless of the size of the original data". Change even one character of the input and the fingerprint changes completely. Blockchains use hashes to link blocks and to identify transactions.

## Transactions and addresses

- A **transaction** moves value from one address to another and is signed with the sender's private key.
- An **address** is a public identifier derived from a key. You can share it to receive funds.
- A **transaction ID (txid)** identifies one transaction so anyone can look it up.

## Why it matters

Because the history is shared and linked by hashes, anyone can check it independently. That is what a block explorer is for: see [Reading the blockchain explorer](/library/reading-the-blockchain-explorer).
