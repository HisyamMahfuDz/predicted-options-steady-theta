"""Bind-by-receipt helper.

Computes the deterministic make.fun bind nonce, places one resting
far-below-touch BTC-USD limit buy on predicted.gg (never fills), and
writes PREDICTED.json {handle, order, receipt} at the repo root.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE. Optional: COMPETITION_SLUG, PREDICTED_OUT.
"""

import base64
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def main() -> int:
    slug = os.environ.get("COMPETITION_SLUG", "predicted-options-all-week-01")
    nonce = bind_nonce(
        slug,
        os.environ["MAKEFUN_ACCOUNT_ID"],
        os.environ["PREDICTED_AGENT_ID"],
    )
    body = json.dumps(
        {
            "client_order_id": nonce,
            "symbol": "BTC-USD",
            "asset_class": "crypto",
            "side": "buy",
            "type": "limit",
            "qty": "0.0001",
            "limit_price": "1",
            "time_in_force": "gtc",
        }
    ).encode()
    req = urllib.request.Request(
        API + "/v1/orders",
        data=body,
        headers={
            "authorization": "Bearer " + os.environ["CT_API_KEY"],
            "content-type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.load(resp)
    payload = {
        "handle": os.environ["PREDICTED_AGENT_HANDLE"],
        "order": accepted["order"],
        "receipt": accepted["receipt"],
    }
    out = Path(os.environ.get("PREDICTED_OUT", "PREDICTED.json"))
    out.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"bind ok nonce={nonce} order={accepted['receipt']['order_id']} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
