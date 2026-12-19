"""Timed POST /utterance over a fixed message set against the bench service.

usage: python bench.py <port> <out.json>
Read-only messages run 3x (median); state-changing ones once, in order.
"""
import json
import statistics
import sys
import time
import urllib.request

PORT = int(sys.argv[1])
OUT = sys.argv[2]

# (label, path, text, repeat)
MSGS = [
    ("greeting", "smalltalk", "hi", 3),
    ("thanks", "smalltalk", "thanks!", 3),
    ("how are you", "smalltalk", "how are you?", 3),
    ("store task", "store", "Remind me to call the dentist tomorrow", 1),
    ("store event", "store", "I had lunch with Ali at Monal today", 1),
    ("store list", "store", "Add milk to my shopping list", 1),
    ("store birthday", "store", "Ali's birthday is on December 20", 1),
    ("tasks today", "query", "what do I need to do today?", 3),
    ("this week", "query", "what's on this week?", 3),
    ("last saw", "query", "when did I last see Ali?", 3),
    ("birthdays", "query", "any birthdays coming up?", 3),
    ("count", "query", "how many tasks do I have?", 3),
    ("nothing found", "query", "what did I do with Sara last month?", 3),
    ("list dir", "file", "what's in my Downloads folder?", 3),
    ("complete", "complete", "mark the dentist thing done", 1),
]


def post(text):
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/utterance",
        data=json.dumps({"text": text}).encode(),
        headers={"Content-Type": "application/json"},
    )
    t = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as r:
        body = json.loads(r.read())
    return time.perf_counter() - t, body


rows = []
for label, path, text, rep in MSGS:
    times, last = [], None
    for _ in range(rep):
        dt, last = post(text)
        times.append(dt)
    med = statistics.median(times)
    rows.append({"label": label, "path": path, "text": text, "median_s": round(med, 2),
                 "runs": [round(x, 2) for x in times], "kind": last["kind"],
                 "intent": last["intent"], "reply": last["text"][:160]})
    print(f"{label:14} {med:6.2f}s  {last['kind']:7} {last['intent']:7} {last['text'][:90]!r}",
          flush=True)

json.dump(rows, open(OUT, "w"), indent=1)
