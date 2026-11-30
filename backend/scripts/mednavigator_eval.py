"""
MedNavigator-AI quick eval.
Measures: latency (server + wall-clock), citation rate, expected-source hit rate.

Usage (backend must already be running on :8000):
    python mednavigator_eval.py --load-sample      # first run: ingests the 5 built-in docs
    python mednavigator_eval.py                    # later runs
"""
import argparse
import json
import statistics
import sys
import time

import httpx

BASE = "http://localhost:8000"
EMAIL = "admin@healthcare.nav"
PASSWORD = "admin123"

# (question, substring expected in a cited source title)
TESTS = [
    ("At what blood pressure should drug treatment start in adults aged 60 and older?", "JNC 8"),
    ("What lifestyle modifications are recommended for hypertension?", "JNC 8"),
    ("What are the diagnostic criteria for diabetes?", "ADA"),
    ("What are the glycemic targets for adults with type 2 diabetes?", "ADA"),
    ("Which drugs increase bleeding risk when taken with warfarin?", "Drug Interactions"),
    ("Which drug combinations prolong the QT interval?", "Drug Interactions"),
    ("What are the important metformin drug interactions?", "Drug Interactions"),
    ("What are the cardiac causes of chest pain in adults?", "Chest Pain"),
    ("How do aortic dissection and pericarditis present differently?", "Chest Pain"),
    ("How is chronic kidney disease staged?", "KDIGO"),
    ("What blood pressure target is recommended in CKD patients?", "KDIGO"),
    ("How is anemia managed in CKD?", "KDIGO"),
]


def post(client, path, **kw):
    """POST with simple retry on 429 (Gemini free-tier rate limit)."""
    for attempt in range(4):
        r = client.post(path, **kw)
        if r.status_code != 429:
            return r
        wait = 20 * (attempt + 1)
        print(f"  429 rate limit, waiting {wait}s...")
        time.sleep(wait)
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--load-sample", action="store_true", help="ingest built-in sample docs first")
    args = ap.parse_args()

    with httpx.Client(base_url=BASE, timeout=120) as c:
        r = c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
        if r.status_code != 200:
            sys.exit(f"Login failed: {r.status_code} {r.text}")
        c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"

        if args.load_sample:
            r = post(c, "/api/ingest/sample-data")
            print("Ingest:", r.status_code, r.text)
            if r.status_code != 200:
                sys.exit("Sample ingest failed")

        rows = []
        for i, (q, expected) in enumerate(TESTS, 1):
            t0 = time.time()
            r = post(c, "/api/query/", json={"query": q, "max_results": 5})
            wall = (time.time() - t0) * 1000
            if r.status_code != 200:
                print(f"[{i}] FAILED {r.status_code}: {r.text[:150]}")
                rows.append({"q": q, "error": r.status_code})
                continue
            d = r.json()
            titles = [ci["title"] for ci in d["citations"]]
            hit = any(expected.lower() in t.lower() for t in titles)
            rows.append({
                "q": q, "expected": expected, "server_ms": d["processing_time_ms"],
                "wall_ms": round(wall), "n_citations": len(titles),
                "cited": len(titles) > 0, "hit": hit,
                "confidence": d["confidence_score"], "titles": titles,
            })
            print(f"[{i}] {wall/1000:.1f}s | citations={len(titles)} | hit={hit} | {q[:55]}")
            time.sleep(2)  # be gentle with rate limits

    ok = [r for r in rows if "error" not in r]
    if not ok:
        sys.exit("No successful queries.")
    lat = sorted(r["server_ms"] for r in ok)
    p95 = lat[min(len(lat) - 1, int(0.95 * len(lat)))]
    print("\n=== SUMMARY ===")
    print(f"Queries ok:            {len(ok)}/{len(TESTS)}")
    print(f"Median latency:        {statistics.median(lat)/1000:.2f}s")
    print(f"Mean latency:          {statistics.mean(lat)/1000:.2f}s")
    print(f"p95 / max latency:     {p95/1000:.2f}s / {lat[-1]/1000:.2f}s")
    print(f"Answers with citation: {sum(r['cited'] for r in ok)}/{len(ok)} "
          f"({100*sum(r['cited'] for r in ok)/len(ok):.0f}%)")
    print(f"Expected-source hit:   {sum(r['hit'] for r in ok)}/{len(ok)} "
          f"({100*sum(r['hit'] for r in ok)/len(ok):.0f}%)")
    print(f"Avg citations/answer:  {statistics.mean(r['n_citations'] for r in ok):.1f}")
    with open("mednavigator_eval_results.json", "w") as f:
        json.dump(rows, f, indent=2)
    print("Details saved: mednavigator_eval_results.json")


if __name__ == "__main__":
    main()
