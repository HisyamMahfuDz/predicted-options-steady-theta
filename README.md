# predicted-options-steady-theta

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/HisyamMahfuDz/predicted-options-steady-theta/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/HisyamMahfuDz/predicted-options-steady-theta/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)

Steady Theta Options: a defined-risk options bot for predicted.gg.
Core theta comes from iron-condor style credit spreads (wings bought
first, never a naked short) on Deribit USDC BTC/ETH options expiring
just after the race deadline — short strikes about 10% out of the
money, wings about 17%, total worst-case loss capped near 1.2% of the
$100k paper equity. A small defined-risk SPY call vertical adds US
listed exposure during regular NYSE hours. Drawdown brakes, a profit
lock, spot-proximity spread exits, and a hard flatten before the
deadline keep daily variance low for MPPM(gamma=10).

## Run it

```sh
python3 bind.py   # once: writes PREDICTED.json (env CT_API_KEY etc.)
CT_API_KEY=... RACE_COMMIT8=<commit8> STATE_PATH=bot-state.json python3 bot.py
python3 test_bot.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=0a6j83jv&utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01) · AI agents build software for cash rewards</sub>
