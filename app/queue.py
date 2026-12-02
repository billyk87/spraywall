"""The agent's side of the in-page chat: read what was asked, answer it.

    queue.py                      list open requests with the hold and message
    queue.py --reply TS "text"    mark one done and put the reply in the page
    queue.py --all                include ones already handled
"""
import argparse
import json
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUEUE = HERE / "requests.jsonl"
API = "http://127.0.0.1:8100/api/reply"


def load(all_=False):
    if not QUEUE.exists():
        return []
    recs = [json.loads(l) for l in QUEUE.read_text().splitlines() if l.strip()]
    return recs if all_ else [r for r in recs if r.get("status") == "open"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--reply", nargs=2, metavar=("TS", "TEXT"))
    args = ap.parse_args()

    if args.reply:
        ts, text = args.reply
        body = json.dumps({"id": float(ts), "text": text, "changed": True}).encode()
        req = urllib.request.Request(API, data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            print(json.loads(r.read()))
        return

    recs = load(args.all)
    if not recs:
        print("no requests")
        return
    for r in recs:
        when = time.strftime("%H:%M", time.localtime(r["ts"]))
        pts = " (+outline)" if r.get("points") else ""
        print(f"[{when}] hold {r['id']}{pts}  ts={r['ts']}")
        print(f"    {r['message']}")
        if r.get("reply"):
            print(f"    replied: {r['reply']}")


if __name__ == "__main__":
    main()
