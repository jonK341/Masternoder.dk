---
title: Proof-of-stake vs proof-of-work
summary: The two main ways blockchains agree on the next block, and which one MasterNoder2 uses.
category: crypto-concepts
tags: proof-of-stake, proof-of-work, consensus, mining, staking
date: 2026-12-13
featured: false
related_links: MN2 Explorer|/explorer/ ; Staking tab|/explorer/?tab=staking
related_articles: staking-explained, blockchain-basics, masternodes-explained
sources: MasterNoder2 White Paper, section 3 ; general consensus concepts
---
Every blockchain needs a **consensus mechanism**: a rule for agreeing which block comes next and who gets to add it.

## Proof-of-work

In proof-of-work, computers compete to solve a puzzle, and the winner adds the next block. This is called mining. It is secure but uses a lot of electricity.

## Proof-of-stake

In proof-of-stake, the right to take part depends on coins that participants lock up (their stake). The white paper states that MasterNoder2 "utilizes a Proof-of-Stake (PoS) consensus algorithm, ensuring energy efficiency and enhanced security."

## Masternodes as an extra layer

Some networks add masternodes on top of the basic consensus. On MN2, the white paper splits incentives between masternodes and staking. See [Masternodes explained](/library/masternodes-explained).

## Quick comparison

| | Proof-of-work | Proof-of-stake |
|---|---|---|
| Who adds blocks | Miners with computing power | Participants with a stake |
| Main resource | Electricity and hardware | Locked coins |
| Common term | Mining | Staking |
