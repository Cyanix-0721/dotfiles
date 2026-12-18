#!/usr/bin/env python3
"""Summarize Dubias fpd detection JSON reports."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path


def iter_reports(obj):
    if isinstance(obj, dict) and isinstance(obj.get("results"), list):
        yield from obj["results"]
    else:
        yield obj


def pct(value) -> str:
    if isinstance(value, (int, float)):
        return f"{value * 100:.1f}%"
    return "n/a"


def num(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    return None


def summarize_label(value) -> str:
    return str(value) if value not in (None, "") else "?"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Summarize one or more Dubias fpd detection reports."
    )
    parser.add_argument("reports", nargs="+", help="Paths to fpd JSON reports")
    args = parser.parse_args(argv)

    all_rounds: list[dict] = []
    all_samples: list[dict] = []

    for raw_path in args.reports:
        path = Path(raw_path)
        data = json.loads(path.read_text(encoding="utf-8"))
        for report in iter_reports(data):
            request = report.get("request") or {}
            bank = report.get("bank") or {}
            print(f"\n== {path}")
            print(
                "model={model} api={api} effort={effort} count={count} repeat={repeat}".format(
                    model=request.get("model"),
                    api=request.get("api"),
                    effort=request.get("effort"),
                    count=request.get("count"),
                    repeat=request.get("repeat"),
                )
            )
            print(
                f"bank: models={bank.get('models')} ref_sha={str(bank.get('reference_sha256', ''))[:12]}"
            )
            for index, round_obj in enumerate(report.get("rounds") or [], 1):
                analysis = round_obj.get("analysis") or {}
                top = (analysis.get("results") or [])[:3]
                top_text = " | ".join(
                    f"{item.get('display_name') or item.get('model')} {pct(item.get('probability'))}"
                    for item in top
                )
                samples = round_obj.get("samples") or []
                complete = sum(1 for sample in samples if sample.get("state") == "complete")
                print(
                    f"round {index}: {summarize_label(analysis.get('prediction'))} "
                    f"{pct(analysis.get('probability'))} "
                    f"[{analysis.get('probability_status')}] "
                    f"samples {complete}/{len(samples)} :: {top_text}"
                )
                all_rounds.append(
                    {
                        "prediction": analysis.get("prediction"),
                        "probability": analysis.get("probability"),
                    }
                )
                all_samples.extend(samples)

    if not all_rounds:
        return 0

    counts = Counter(
        round_info["prediction"]
        for round_info in all_rounds
        if round_info["prediction"]
    )
    print("\n== aggregate ==")
    print(f"rounds={len(all_rounds)}")
    print(f"most_common_first={counts.most_common(3)}")

    complete_samples = [s for s in all_samples if s.get("state") == "complete"]
    numbers = sum(int(s.get("count") or 0) for s in all_samples)
    print(f"samples={len(all_samples)} complete={len(complete_samples)} numbers={numbers}")

    tps = [
        value
        for sample in complete_samples
        if (value := num((sample.get("throughput") or {}).get("tokensPerSecond"))) is not None
    ]
    if tps:
        print(
            f"visible_tps: median={statistics.median(tps):.1f} "
            f"mean={statistics.mean(tps):.1f} max={max(tps):.1f}"
        )

    first_byte = [
        value
        for sample in complete_samples
        if (value := num(sample.get("firstByteMs"))) is not None
    ]
    ttft = [
        value
        for sample in complete_samples
        if (value := num((sample.get("throughput") or {}).get("ttftMs"))) is not None
    ]
    if first_byte:
        print(f"first_byte_ms: median={statistics.median(first_byte):.0f} max={max(first_byte):.0f}")
    if ttft:
        print(f"first_text_ms: median={statistics.median(ttft):.0f} max={max(ttft):.0f}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
