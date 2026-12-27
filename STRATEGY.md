# Strategy notes and risk review

Objective: annualized MPPM(gamma=10) over five NYSE sessions; paid
places need MPPM > 0 (beat cash). Gamma 10 punishes variance about
five times the daily variance, so the book is sized for small, steady
daily P&L rather than directional lottery exposure.

## Book
- Deribit USDC BTC/ETH credit spreads, expiry 8 Jan 2027 (four days
  after the 4 Jan deadline, so theta is meaningful but expiry itself
  is outside the window; everything is flattened on 4 Jan).
  Short strikes ~10% OTM, wings ~17% OTM, wings bought before shorts
  are sold and shorts bought back before wings are sold, so risk is
  defined at every instant. No naked shorts, no unbounded loss.
- Live check at build (27 Dec 2026 ~20:24Z, BTC ~$50.1k, ETH ~$1,605,
  IV ~60-70%): four spreads, combined credit about $124, combined
  worst-case loss about $1,151 (1.15% of equity). Credit is roughly
  8.5-10.5% of width; fees (0.03% of coin value, capped at 12.5% of
  premium) and bid/ask crossing are the main drag, which is why legs
  quoted wider than 9.8% of mid or with tiny premium are skipped.
- US leg: one SPY call vertical (buy ~3% ITM strike, sell +30) in
  regular hours. Defined debit risk, modest equity beta, and it puts
  a US listed fill in the window so scoring uses the NYSE grid.

## Brakes
- Spread exit if spot comes within 3.5% of a short strike or the
  spread mark reaches 2.2x entry credit.
- Equity -0.8%: close all spreads, no re-entry. Equity -1.2%: also
  close the US vertical when the market is open.
- Equity +0.4%: profit lock, close spreads and stop opening.
- Flatten Deribit spreads from 4 Jan 18:00Z, US vertical from
  4 Jan 20:30Z (15:30 New York), before the 21:30Z deadline.
- Order cap 60, every race order tagged mf1.<commit8>.<n> with the
  counter persisted before sending; options only, so
  out_of_class_fills stays 0 apart from the resting bind order.

## Known weaknesses (accepted)
- A fast 8-10% crypto move before a management cycle closes a spread
  can realise a few hundred dollars of loss; the 2-minute cycle and
  the 3.5% proximity exit bound this but cannot remove gap risk.
- Theta on $124 of credit is only about $8-15/day if spot is quiet;
  crossing spreads to close eats part of it. Sizing up further would
  raise tail variance faster than expected MPPM at gamma 10.
- SPY spot comes from free public endpoints (Nasdaq, then Stooq);
  if both fail the US leg is deferred, never guessed.
