"""Deterministic TUNE/HOLDOUT split of the large set (sha1(id) parity) and a result viewer.

HOLDOUT details are never printed unless --reveal is passed; the default view shows TUNE only.
  split.py ids tune|holdout            ids, one per line (feed to run.py --ids-file)
  split.py score DIR [--tag shard|rerun-shard-all]   TUNE / HOLDOUT pass rates (counts only)
  split.py fails DIR [--cat X] [--reveal]            failing TUNE cases (prompt, reply, why)
"""
import argparse, glob, hashlib, json, sys
from pathlib import Path


def half(case_id: str) -> str:
    return "tune" if int(hashlib.sha1(case_id.encode()).hexdigest(), 16) % 2 == 0 else "holdout"


def load(d: str):
    out = {}
    for f in sorted(glob.glob(str(Path(d) / "*.json"))):
        if Path(f).name.startswith(("scorecard", "summary", "small")):
            continue
        try:
            for r in json.load(open(f)).get("results", []):
                out[r["id"]] = r  # later files (reruns) override
        except Exception:
            pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--cat", default="")
    ap.add_argument("--reveal", action="store_true")
    a = ap.parse_args()
    if a.cmd == "ids":
        # ids are positional (L-<cat>-<nn>): taken from the results dir
        res = load(str(Path(__file__).parent / "results" / "large"))
        for i in sorted(res):
            if half(i) == a.arg:
                print(i)
        return
    if a.cmd == "cases":      # the TUNE cases of one category, as written in the yaml (prompt + expectation)
        import yaml
        for f in sorted(glob.glob(str(Path(__file__).parent / "large" / "cases-*.yaml"))):
            for sec in (yaml.safe_load(open(f)) or {}).get("sections", [yaml.safe_load(open(f))]):
                for i, c in enumerate(sec.get("cases", []), 1):
                    cid = f"L-{sec.get('cat')}-{i:03d}"
                    if sec.get("cat") == a.arg and (half(cid) == "tune" or a.reveal):
                        print(cid, json.dumps({k: v for k, v in c.items() if k != "src"}, ensure_ascii=False)[:600])
        return
    res = load(a.arg)
    if a.cmd == "score":
        for h in ("tune", "holdout"):
            rs = [r for r in res.values() if half(r["id"]) == h]
            ok = sum(1 for r in rs if r.get("pass"))
            print(f"{h:8} {ok}/{len(rs)} = {100*ok/max(1,len(rs)):.1f}%")
    elif a.cmd == "fails":
        for i, r in sorted(res.items()):
            if r.get("pass") or (a.cat and r["cat"] != a.cat):
                continue
            if half(i) != "tune" and not a.reveal:
                continue
            print(f"## {i} [{r['cat']}]")
            for t in r["turns"]:
                print(f"  say: {t['say']}\n  reply[{t.get('intent')}/{t.get('kind')}]: {str(t.get('reply'))[:200]}")
                if t.get("writes", {}).get("added"):
                    print(f"  added: {json.dumps(t['writes']['added'])[:200]}")
                if t.get("failures"):
                    print(f"  FAIL: {t['failures']}")


main()
