#!/usr/bin/env python3
"""Measure GET API response times and export raw samples + summary CSV.

Example:
  python scripts/benchmark_api.py --base-url https://voice-assistant-api-xccx.onrender.com --requests 100 --warmup 10

Uses only Python standard library. Measurements are end-to-end from the machine
running this script and therefore include network latency and TLS overhead.
"""
from __future__ import annotations

import argparse
import csv
import math
import statistics
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROUTES = ["/health", "/api/suppliers", "/api/products", "/api/deliveries"]


def get_once(url: str, timeout: float) -> tuple[int, float]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "CloudVoiceAssistant-API-Benchmark/1.0", "Accept": "application/json"},
        method="GET",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()  # Include response-body download in elapsed time.
            status = response.status
    except urllib.error.HTTPError as exc:
        exc.read()
        status = exc.code
    elapsed_ms = (time.perf_counter() - started) * 1000
    return status, elapsed_ms


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile, with rank = ceil(p*n)."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark read-only API endpoints.")
    parser.add_argument("--base-url", default="https://voice-assistant-api-xccx.onrender.com")
    parser.add_argument("--requests", type=int, default=100, help="Measured requests per route")
    parser.add_argument("--warmup", type=int, default=10, help="Unmeasured warm-up requests per route")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--out-dir", default="benchmark-results")
    args = parser.parse_args()

    if args.requests < 1 or args.warmup < 0:
        parser.error("--requests must be >= 1 and --warmup must be >= 0")

    base = args.base_url.rstrip("/")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    raw_path = out_dir / f"api_samples_{stamp}.csv"
    summary_path = out_dir / f"api_summary_{stamp}.csv"

    samples: list[dict[str, object]] = []
    summaries: list[dict[str, object]] = []

    print(f"Target: {base}")
    print(f"Measured requests per route: {args.requests}; warm-up: {args.warmup}")
    print("Requests are sequential; this is a response-time test, not a concurrency/load-capacity test.")

    for route in ROUTES:
        url = base + route
        print(f"\nTesting {route} ...")
        for i in range(args.warmup):
            status, elapsed = get_once(url, args.timeout)
            if status != 200:
                raise SystemExit(f"Warm-up failed: {url} returned HTTP {status}")

        times: list[float] = []
        for i in range(1, args.requests + 1):
            status, elapsed = get_once(url, args.timeout)
            samples.append({
                "route": route,
                "request_number": i,
                "status": status,
                "response_time_ms": f"{elapsed:.4f}",
            })
            if status != 200:
                raise SystemExit(f"Measured request failed: {url} returned HTTP {status}; raw samples: {raw_path}")
            times.append(elapsed)

        summary = {
            "route": route,
            "requests": len(times),
            "mean_ms": statistics.mean(times),
            "median_ms": statistics.median(times),
            "p95_ms": percentile(times, 0.95),
            "min_ms": min(times),
            "max_ms": max(times),
        }
        summaries.append(summary)
        print(
            f"n={len(times)} mean={summary['mean_ms']:.2f} ms "
            f"median={summary['median_ms']:.2f} ms p95={summary['p95_ms']:.2f} ms "
            f"min={summary['min_ms']:.2f} ms max={summary['max_ms']:.2f} ms"
        )

    with raw_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=["route", "request_number", "status", "response_time_ms"])
        writer.writeheader()
        writer.writerows(samples)

    fields = ["route", "requests", "mean_ms", "median_ms", "p95_ms", "min_ms", "max_ms"]
    with summary_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for row in summaries:
            writer.writerow({key: (f"{row[key]:.4f}" if isinstance(row[key], float) else row[key]) for key in fields})

    print("\nSaved:")
    print(f"  Raw measurements: {raw_path}")
    print(f"  Summary table:    {summary_path}")
    print("\nSend the summary CSV (and preferably the raw CSV) to prepare the final thesis subsection.")


if __name__ == "__main__":
    main()
