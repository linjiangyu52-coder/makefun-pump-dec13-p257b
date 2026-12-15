# Bundle Wake: concentrated fast risers, creator-clean exits

[![make.fun competition](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![make.fun rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/makefun-pump-dec13-p257b/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![make.fun reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/makefun-pump-dec13-p257b/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

A deterministic paper-trading bot for the make.fun Pump.fun 6h free paper
replay (Dec 13), ranked by net PnL. Paper money only; no real funds traded.

## Strategy

Dev-window anatomy: coins that graduate usually cross a mid-size real
reserve within a few dozen slots, carried by a concentrated set of wallets,
and a creator sell is close to a death certificate. So the bot:

- buys a first clip only when a young coin is already at >= 44.5 SOL real
  reserve, reached it fast, has at most 22 distinct buyers, a sell share
  under 32%, and the creator has not sold;
- adds a clip at each +25% real-reserve milestone while the push continues
  (never averaging into a fade), up to 3 SOL per coin;
- exits all at once when the creator sells, the sell share spikes, the
  reserve stalls, a -12% stop or a trailing stop under the peak mark hits;
- runs small 0.011 SOL guardrail round trips while the main book is quiet
  so the distinct-coin minimum is met.

`main.py` is the entrypoint; `vendor/makefun_bot.py` is the official
make.fun Python SDK shim from the competition kit. No clock, no random,
no network: the same batches always produce the same orders.

## License

MIT (see LICENSE).
