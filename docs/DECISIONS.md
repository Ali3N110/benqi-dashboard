# Decisions

What was unclear, what was chosen, and how it was checked. Amounts are from December 23, 2026 unless a date is given.

## Staking

**AVAX staked.** `(sAVAX supply - sAVAX in open unstake requests) x redemption rate`.
Until November 24, 2026 a request moved sAVAX into the contract and the supply did not change. The upgrade burned the sAVAX of all open requests, and since then every request burns at once. `totalPooledAvax()` therefore dropped on that day without anyone acting. Leaving open requests out on both sides gives one definition for the whole history. After the upgrade it equals `totalPooledAvax()`.

**Open requests before the upgrade.** A request could be claimed 15 to 17 days after it was made and lapsed after that. Owners could also cancel. Open requests are rebuilt from `UnlockRequested`, `Redeem` and `UnlockCancelled` events with that window. Check: at the upgrade block the rebuilt amount equals the sAVAX the upgrade burned, to the wei (204,295.0481848888 sAVAX).

**sAVAX sitting in its own contract.** About 143,500 sAVAX is held by the contract itself: lapsed requests nobody took back, and tokens sent there by mistake. It is part of the supply and still earns rewards, so it stays in AVAX staked.

**Splitting a change in USD.** For each day: price = yesterday's AVAX x price change; flows = change in staked sAVAX x today's rate x today's price; rewards = yesterday's sAVAX x rate change x today's price. The daily parts are added up. The sum equals the change exactly, whatever the length of the period.

**Net flow.** Uses the change in staked sAVAX, not stakes minus requests, because old requests that were cancelled or lapsed went back to being staked. Since the upgrade both ways give the same number, and the pipeline checks that every day.

**Yield.** Growth of the rate over 30 days, compounded. Days with more than three times the median daily growth are left out, and the average of the remaining days is used. Rewards of very large validators arrive on one day, for example on October 29, November 13 and November 28, 2026.

**Queue waits.** A request can be claimed when 2 days have passed and the contract has set aside enough AVAX for its position in the queue. The amount set aside is rebuilt from every movement of AVAX (stakes, rewards, deposits, withdrawals, claims) and must match the contract's balance and `outstandingWithdrawalAvax()`. The summary uses only requests older than the oldest one still unpaid, so slow requests are not left out. Before the upgrade the wait was the contract's `cooldownPeriod()`, 15 days for the whole history. The result was tested on 24 requests by simulating `redeem(0)` from the owner's address: 24 of 24 were refused just before the 2-day mark and paid just after it, including the largest one (46,762 AVAX on December 14, 2026). BENQI announced waits of about 2 to 14 days; so far the measured wait is always the minimum. November 24 is left out of both sides.

**Event source.** Event logs come from a public Avalanche node (`eth_getLogs`). Routescan was compared first and its index lacked some events, for example 62 of 16,000 sAVAX reward events. The node's logs rebuild the supply to the wei at every block tested, so the node is used and Routescan is only the fallback.

## Validators

**Which delegations are BENQI's.** Those whose rewards go to `P-avax19zfygxaf59stehzedhxjesads0p5jdvfeedal0`. Their sum matched Snowtrace's BENQI page on December 23: 20,167,629 AVAX, 33,458 delegations, 110 validators, 51.81% of delegated AVAX.

**Why delegated AVAX is lower than the backing.** 3,016,000 AVAX is the self-stake of nine validators that pay their rewards to BENQI's address, one of them with 3,000,000 AVAX. A small amount is on the C-Chain for the queue. AVAX whose term has ended waits in BENQI's P-Chain wallet until it is delegated again: about 329,000 AVAX on December 27, 2026, which stopped that day's refresh because the check did not count it yet. The wallet is known from the delegations themselves: 40 of 40 sampled ones and all funded validators return their stake to it, and every run samples it again. AVAX moving between the chains is counted too: transfers sent but not claimed yet, in both directions, and the balance of the one C-Chain wallet that takes AVAX out of the sAVAX contract and brings it back (about 20 AVAX when idle). Transfers are normally claimed within seconds, but the largest single return was 1.67M AVAX, on June 22, 2026. If the only public host for unclaimed transfers does not answer, that part is left out and the 1% limit still applies. Both chains are now read in the same minute, and a reading that is off by more than 1% is taken once more, because a stake that ends during the reading can be counted twice. These parts explain the backing to within about 0.01%.

**History.** The P-Chain API only lists active delegations. The daily job stores one reading per day in `data/cache/pchain/`, starting with this dashboard, and earlier days are not estimated. `scripts/backfill_delegations.py` can rebuild finished delegations since September 1, 2026 from the Avalanche Data API. That run was stopped by the API's rate limit before it was complete, so its partial result is not used.

**Open Pool and Miles Pool.** The chain does not say which pool a delegation came from. The Open Pool accepts only validators with a 2% fee, so stake at a higher fee must be from the Miles Pool. The page shows this as a limit and never as the split.

## Lending

**Accrued values.** Compound-style markets store debt as of the last transaction. Every read runs `accrueInterest()` first in the same simulated call, for every market, so cash, loans, reserves and exchange rates are current at that block. The independent check uses `totalBorrowsCurrent()` and `exchangeRateCurrent()`.

**Markets.** From `getAllMarkets()` on every run. qiTokens have 8 decimals; the pipeline stops if one does not. Labels ending in `.e` are bridged tokens; several share a symbol on chain with the native one.

**Prices.** BENQI's own oracle at the same block. AVAX in the staking section uses the Chainlink AVAX / USD feed.

**Borrowers.** Debt can only start with a `Borrow` event, so all borrowers ever are checked and those with debt are kept. The sum must match every market's total. Each account's collateral and debt must reproduce `getAccountLiquidity()`.

**Stress.** AVAX and sAVAX fall together, nothing else moves and nobody reacts. This shows exposure. It is not a forecast.

**Uncovered debt.** Debt minus collateral of accounts whose collateral is worth less than their debt at oracle prices.

**Liquidations.** Priced at the oracle price of the block before. Events below $10, and events older than one year and below $5,000, use the price at the end of that day, to avoid thousands of requests to free servers.

## TVL, fees and revenue

**TVL.** Staking = AVAX backing sAVAX. Lending = cash, without loans. sAVAX in BENQI Lending is in both. DefiLlama uses the same method, removes the overlap and includes the isolated markets.

**Fees.** Staking: `AccrueRewards` events, both parts, times the day's closing AVAX price. Lending: growth of each market's borrow index times its loans. Revenue is the protocol part of rewards (10%) and the reserve factor of each market. Both are compared with DefiLlama over 30 days (limits: 5% for staking, 10% for lending, since DefiLlama prices within the day).

## Where sAVAX is

Balances of BENQI Lending, Aave V3, Aave V4 and seven sAVAX / WAVAX pools are read every day. Each sAVAX is counted once, at the address holding it. The 100 largest holders are sorted by code: no code (or a wallet with delegated code) is a wallet, a contract that lists sAVAX as one of its two tokens is a pool. No owner is guessed.

**Market price.** From the pool holding the most value, if it holds at least 25,000 AVAX and at least 10 AVAX of value on each side. The second rule matters: on July 21, 2026 the largest pool held 104,764 AVAX and 0.85 sAVAX, and its price sat 6.9% above redemption with nothing left to trade. LFJ v1 can sit 0.3% off without trades because of its fee, so it is only listed.

## Dates

- **Isolated markets.** Paused on May 4, 2026, 19:12:20 UTC ([transaction](https://snowtrace.io/tx/0x0c4ecf15bae363284fe4a6a7c201a3c6b75542376e595025ea3341f1957c2842)). BENQI's [statement of May 8](https://x.com/BenqiFinance/status/2052625080916558326) describes an attack on the oracle. A [post of May 15](https://x.com/BenqiFinance/status/2055309876679823584) refers to the wind-down announced the day before. Collateral factors were set to 0 on May 29.
- **Helicon.** September 22, 2026, 15:00 UTC, from avalanchego's upgrade schedule.
- **65/35 split.** [BENQI's post of October 11, 2026](https://x.com/BenqiFinance/status/2109275334235541917).
- **New queue.** November 24, 2026, 09:59:20 UTC ([transaction](https://snowtrace.io/tx/0x76efed6743804a2d13c87258df67a3bd2a31c3fe985e4a3b2c8bab5277bcab54)).

## Left out

- **QI treasury.** No official source lists the address.
- **Circulating QI.** No verified definition, so shares use total supply.
- **Exact Open Pool and Miles Pool split.** Not provable on chain.
- **History of health factors.** Only the current state is calculated; a daily archive starts with this dashboard in `data/cache/risk/`.
- **Ignite registrations in old event formats.** Only the current format is decoded.

## Running it

- Free public endpoints are shared over three C-Chain hosts and two P-Chain hosts with a minimum gap for each. A server that asks for a long pause is skipped.
- Event positions and caches move forward only after every hard check passed.
- The first download of events is resumable with `BENQI_BACKFILL=1`.
