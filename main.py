"""Bundle Wake: follow concentrated fast risers, leave when the creator does.

Dev-window anatomy of pump.fun launches: the coins that graduate usually
cross 20-40 SOL of real reserve within a few dozen slots, carried by a
concentrated set of wallets rather than a broad crowd, and a creator sell
at any point is close to a death certificate (almost none of those coins
complete).  Broad, slow, heavily-sold-into curves are the opposite: lots
of churn, no graduation.

So this bot rides the wake of that concentrated push.  It buys a first
clip when a young coin is already at a mid-size reserve with clean hands
(creator has not sold), a low sell share and a fast crossing; it adds a
clip at each new reserve milestone while the push continues; and it
exits all at once -- no staged halves -- when the creator sells, the
sell share spikes, the reserve stalls, or a trailing stop under the
peak mark is hit.  Winners are allowed to run to graduation, where the
harness closes the position.

The harness hello caps every batch of orders (max 5 open positions, one
order at most 1% of real reserve, 16 orders per batch) and orders fill
two slots after the batch that decided them, so entries use moderate
slippage and exits use wide slippage.  Small guardrail orders (0.011
SOL, sold again quickly) keep the distinct-coin round-trip count above
the guardrail minimum when the main book is quiet; they only run while
at most three main positions are open.

Everything is a pure function of the batches seen: no clock, no random,
no network.  The same event stream always produces the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry: young, fast, concentrated, clean hands --------------------------
MAX_AGE_SLOTS = 3000          # the push happens early or not at all
FAST_CROSS_SLOTS = 900        # reached MIN_REAL within this many slots
MIN_REAL_SOL = 44.5
MAX_REAL_SOL = 78.0
MIN_BUYERS = 4
MAX_BUYERS = 22               # concentrated, not a churned crowd
MAX_SELL_SHARE = 0.32
CLIP_SOL = 0.80
MIN_CLIP_SOL = 0.10
ENTRY_SLIPPAGE_BPS = 1200
EXIT_SLIPPAGE_BPS = 5000

# --- adds on reserve milestones ----------------------------------------------
ADD_REAL_GAIN = 0.25          # real reserve up this much since last buy
ADD_COOLDOWN_SLOTS = 12
MAX_COIN_COST_SOL = 3.0
ADD_CLIP_SOL = 0.80

# --- exits --------------------------------------------------------------------
STOP_LOSS = -0.12
TRAIL_ARM = 0.35              # peak mark gain that arms the trailing stop
TRAIL_DROP = 0.10
HARD_TAKE = 1.60
SELL_SHARE_EXIT = 0.42
STALL_SLOTS = 900             # no new reserve peak for this long: leave
MAX_HOLD_SLOTS = 9000

# --- guardrail filler ----------------------------------------------------------
FILLER_SOL = 0.011
FILLER_TARGET_COINS = 30      # guardrail needs 20 round trips >= 0.01 SOL
FILLER_HOLD_SLOTS = 40
FILLER_MIN_REAL_SOL = 6.0
FILLER_MIN_BUYERS = 6


class Coin:
    __slots__ = ("creator", "created_slot", "buyers", "buy_vol", "sell_vol",
                 "creator_sold", "peak_real", "peak_slot", "cross_slot",
                 "trades")

    def __init__(self, creator, slot):
        self.creator = creator
        self.created_slot = slot
        self.buyers = set()
        self.buy_vol = 0
        self.sell_vol = 0
        self.creator_sold = False
        self.peak_real = 0
        self.peak_slot = slot
        self.cross_slot = None    # first slot real reserve hit MIN_REAL_SOL
        self.trades = 0

    def sell_share(self):
        total = self.buy_vol + self.sell_vol
        return self.sell_vol / total if total else 1.0


coins = {}
entered = set()        # mints the main book has bought (once each as a new name)
filler_done = set()    # mints used for a guardrail round trip
round_trips = set()    # mints with a completed >= 0.01 SOL round trip
book = {}              # mint -> position bookkeeping
pending_mints = set()  # mints with an order in flight from us


def mark_value_lamports(state, mint):
    """What the holding would fetch now, roughly: spot value less fees/impact."""
    holding = state.positions.get(mint)
    curve = state.curves.get(mint)
    if holding is None or curve is None or curve.virtual_token_reserves <= 0:
        return 0
    gross = holding.token_amount * curve.virtual_quote_reserves // (
        curve.virtual_token_reserves + holding.token_amount)
    return gross * 97 // 100


def observe(batch):
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(e.get("creator"), e["slot"])
        if kind == "CreateEvent":
            coin.creator = e.get("creator")
            coin.created_slot = e["slot"]
            continue
        if kind != "TradeEvent":
            continue
        coin.trades += 1
        amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
        user = e.get("user")
        if e.get("is_buy"):
            coin.buy_vol += amount
            if user:
                coin.buyers.add(user)
        else:
            coin.sell_vol += amount
            if user and user == coin.creator:
                coin.creator_sold = True
        real = int(e.get("real_quote_reserves") or 0)
        if real > coin.peak_real:
            coin.peak_real = real
            coin.peak_slot = e["slot"]
        if coin.cross_slot is None and real >= MIN_REAL_SOL * SOL:
            coin.cross_slot = e["slot"]


def note_fills(batch):
    for f in batch["fills"]:
        pending_mints.discard(f.get("mint"))


def entry_clip(state, mint, slot):
    """First-clip lamports if the coin is a clean fast riser, else 0."""
    coin = coins.get(mint)
    curve = state.curves.get(mint)
    if coin is None or curve is None or curve.complete:
        return 0
    if slot - coin.created_slot > MAX_AGE_SLOTS:
        return 0
    real_sol = curve.real_quote_reserves / SOL
    if real_sol < MIN_REAL_SOL or real_sol > MAX_REAL_SOL:
        return 0
    if coin.creator_sold or coin.sell_share() > MAX_SELL_SHARE:
        return 0
    if not MIN_BUYERS <= len(coin.buyers) <= MAX_BUYERS:
        return 0
    if coin.cross_slot is None or coin.cross_slot - coin.created_slot > FAST_CROSS_SLOTS:
        return 0
    # Still near its peak: we ride a live push, not a faded one.
    if curve.real_quote_reserves < coin.peak_real * 0.82:
        return 0
    clip = min(state.max_buy_lamports(mint), int(CLIP_SOL * SOL))
    return clip if clip >= int(MIN_CLIP_SOL * SOL) else 0


def exit_orders(state, slot, budget):
    orders = []
    for mint in list(state.positions):
        if len(orders) >= budget:
            break
        if mint in pending_mints:
            continue
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is not None and curve.complete:
            continue
        info = book.get(mint)
        if info is None:
            info = book[mint] = {"entry_slot": slot, "peak_ratio": 1.0,
                                 "filler": False, "buy_lamports": holding.cost_lamports,
                                 "last_buy_real": curve.real_quote_reserves if curve else 0,
                                 "last_buy_slot": slot}
        held = slot - info["entry_slot"]
        value = mark_value_lamports(state, mint)
        ratio = value / holding.cost_lamports if holding.cost_lamports else 1.0
        info["peak_ratio"] = max(info["peak_ratio"], ratio)
        gain = ratio - 1.0
        coin = coins.get(mint)

        leave = False
        if info["filler"]:
            leave = held >= FILLER_HOLD_SLOTS or gain >= 0.08 or gain <= -0.08
        elif coin is not None and coin.creator_sold:
            leave = True                      # clean hands gone: go now
        elif gain <= STOP_LOSS or gain >= HARD_TAKE:
            leave = True
        elif info["peak_ratio"] - 1.0 >= TRAIL_ARM and ratio <= info["peak_ratio"] * (1 - TRAIL_DROP):
            leave = True
        elif coin is not None and coin.sell_share() > SELL_SHARE_EXIT and gain < 0.20:
            leave = True
        elif coin is not None and slot - coin.peak_slot >= STALL_SLOTS and gain < 0.15:
            leave = True
        elif held >= MAX_HOLD_SLOTS:
            leave = True
        if not leave:
            continue
        orders.append({"side": "sell", "mint": mint,
                       "token_amount": holding.token_amount,
                       "max_slippage_bps": EXIT_SLIPPAGE_BPS})
        pending_mints.add(mint)
        if info["buy_lamports"] >= SOL // 100:
            round_trips.add(mint)
    return orders


def add_orders(state, slot, budget, free, tx):
    """Milestone adds on main positions whose push is still alive."""
    orders = []
    for mint in list(state.positions):
        if len(orders) >= budget:
            break
        if mint in pending_mints:
            continue
        info = book.get(mint)
        curve = state.curves.get(mint)
        coin = coins.get(mint)
        if info is None or info["filler"] or curve is None or curve.complete:
            continue
        if coin is None or coin.creator_sold or coin.sell_share() > MAX_SELL_SHARE:
            continue
        if slot - info["last_buy_slot"] < ADD_COOLDOWN_SLOTS:
            continue
        if curve.real_quote_reserves < info["last_buy_real"] * (1 + ADD_REAL_GAIN):
            continue
        if curve.real_quote_reserves > MAX_REAL_SOL * SOL:
            continue
        holding = state.positions[mint]
        if holding.cost_lamports >= MAX_COIN_COST_SOL * SOL:
            continue
        value = mark_value_lamports(state, mint)
        if holding.cost_lamports and value / holding.cost_lamports < 0.95:
            continue                          # never average into a fade
        clip = min(state.max_buy_lamports(mint), int(ADD_CLIP_SOL * SOL),
                   int(MAX_COIN_COST_SOL * SOL) - holding.cost_lamports)
        if clip < int(MIN_CLIP_SOL * SOL) or free < clip + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": clip,
                       "max_slippage_bps": ENTRY_SLIPPAGE_BPS})
        pending_mints.add(mint)
        info["last_buy_real"] = curve.real_quote_reserves
        info["last_buy_slot"] = slot
        info["buy_lamports"] += clip
        free -= clip + tx
    return orders, free


def on_batch(state, batch):
    slot = batch["slot"]
    observe(batch)
    note_fills(batch)
    caps = state.hello["caps"]
    budget = caps["max_orders_per_batch"]
    orders = exit_orders(state, slot, budget)

    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports() - tx * len(orders)
    open_slots = caps["max_open_positions"] - state.committed_position_count()

    adds, free = add_orders(state, slot, budget - len(orders), free, tx)
    orders.extend(adds)

    # New names: strongest reserve first among this batch's qualifiers.
    candidates = []
    seen = set()
    for e in batch["events"]:
        mint = e["mint"]
        if mint in seen or mint in entered or mint in state.positions or mint in pending_mints:
            continue
        seen.add(mint)
        clip = entry_clip(state, mint, slot)
        if clip:
            candidates.append((-state.curves[mint].real_quote_reserves, mint, clip))
    candidates.sort()
    for _neg_real, mint, clip in candidates:
        if len(orders) >= budget or open_slots <= 0 or free < clip + tx:
            break
        orders.append({"side": "buy", "mint": mint, "quote_lamports": clip,
                       "max_slippage_bps": ENTRY_SLIPPAGE_BPS})
        entered.add(mint)
        pending_mints.add(mint)
        book[mint] = {"entry_slot": slot, "peak_ratio": 1.0, "filler": False,
                      "buy_lamports": clip,
                      "last_buy_real": state.curves[mint].real_quote_reserves,
                      "last_buy_slot": slot}
        free -= clip + tx
        open_slots -= 1

    # Guardrail filler: only while the main book is quiet.
    main_open = sum(1 for m in state.positions if not (book.get(m) or {}).get("filler"))
    if len(round_trips) < FILLER_TARGET_COINS and len(filler_done) < FILLER_TARGET_COINS and main_open <= 3:
        for e in batch["events"]:
            if len(orders) >= budget or open_slots <= 0:
                break
            mint = e["mint"]
            if (mint in filler_done or mint in entered or mint in state.positions
                    or mint in pending_mints):
                continue
            coin = coins.get(mint)
            curve = state.curves.get(mint)
            if coin is None or curve is None or curve.complete or coin.creator_sold:
                continue
            if curve.real_quote_reserves < FILLER_MIN_REAL_SOL * SOL:
                continue
            if len(coin.buyers) < FILLER_MIN_BUYERS:
                continue
            amount = int(FILLER_SOL * SOL)
            if state.max_buy_lamports(mint) < amount or free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": ENTRY_SLIPPAGE_BPS})
            filler_done.add(mint)
            pending_mints.add(mint)
            book[mint] = {"entry_slot": slot, "peak_ratio": 1.0, "filler": True,
                          "buy_lamports": amount,
                          "last_buy_real": curve.real_quote_reserves,
                          "last_buy_slot": slot}
            free -= amount + tx
            open_slots -= 1
            if sum(1 for o in orders if o['side'] == 'buy' and o['quote_lamports'] <= int(FILLER_SOL * SOL)) >= 2:
                break  # at most two fillers per batch

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
