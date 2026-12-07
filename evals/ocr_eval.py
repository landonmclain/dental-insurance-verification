"""OCR eval: read every sample card with a real vision model, score it, report.

Runs the production code path — ``extract_vlm`` for the read and the pipeline's
own validation gate (``Pipeline._validate``) for the halt/proceed decision
— on every card in ``data/cards``, against the hand-checked legibility labels in
``evals/ocr_labels.json``. No eligibility call is made; nothing reaches Stedi.

    # the model configured in .env
    uv run python -m evals.ocr_eval

    # a specific model / server, three passes to check stability
    uv run python -m evals.ocr_eval --model local:swift-1.5-iq2_xs \\
        --local-url http://localhost:8080/v1 --runs 3

    # re-score a finished run without calling the model again
    uv run python -m evals.ocr_eval --rescore evals/results/ocr_<...>.jsonl

Each read is appended to the JSONL as it finishes, so ``--out`` with an existing
file resumes an interrupted run. The markdown report is written next to it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from evals.ocr_score import FIELDS, load_labels, printed_values, render_markdown, summarize

REPO = Path(__file__).resolve().parent.parent
CARDS_DIR = REPO / "data" / "cards"
RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9.]+", "-", model).strip("-")


def read_card(image: Path, label: dict, run: int, model: str) -> dict:
    """One read: the model's fields and confidences, and what the gate decided."""
    from insurance_verify.extract.vlm import extract_vlm
    from insurance_verify.pipeline import Pipeline

    sidecar = json.loads(image.with_suffix(".json").read_text())
    row = {
        "card": image.stem,
        "condition": label["condition"],
        "hidden": label["hidden"],
        "run": run,
        "model": model,
        "truth": printed_values(sidecar),
    }
    start = time.monotonic()
    try:
        result = extract_vlm(image)
    except Exception as exc:  # a failed call is a result, not a crash
        return {
            **row,
            "error": f"{type(exc).__name__}: {exc}",
            "latency_s": time.monotonic() - start,
        }
    gate = Pipeline()
    missing = gate._missing_fields(result)
    doubtful = gate._low_confidence_fields(result)
    registry = gate._registry_failures(result)
    return {
        **row,
        "pred": {f: getattr(result.card, f) for f in FIELDS},
        "self_conf": result.self_confidence,
        "proxy_conf": result.confidences,
        "proxy_overall": result.overall_confidence,
        # The gate's decision at run time, for the log. The report doesn't use
        # it: scoring replays every saved read through the CURRENT gate.
        "gate_passed": gate._validate(result),
        "gate_missing": missing + [f"{label} (low confidence)" for label, _ in doubtful] + registry,
        "latency_s": round(time.monotonic() - start, 2),
        "error": None,
    }


def _load_rows(path: Path) -> list[dict]:
    """Rows of a run, one per (card, run): a resumed run retries failed calls,
    so a later row replaces an earlier one."""
    if not path.exists():
        return []
    latest: dict[tuple, dict] = {}
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            latest[(row["card"], row["run"])] = row
    return list(latest.values())


def write_report(jsonl: Path) -> Path:
    rows = _load_rows(jsonl)
    summary = summarize(rows)
    md = jsonl.with_suffix(".md")
    md.write_text(render_markdown(summary, rows, f"OCR eval — {jsonl.stem}"))
    jsonl.with_suffix(".summary.json").write_text(json.dumps(summary, indent=2, default=dict))
    return md


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--model", help="vision model, same prefix rules as IV_VISION_MODEL")
    ap.add_argument("--local-url", help="local server root (overrides IV_LOCAL_URL)")
    ap.add_argument("--runs", type=int, default=1, help="passes over the cards (default 1)")
    ap.add_argument("--cards", default="*", help="glob over card stems, e.g. '*member_blocked*'")
    ap.add_argument("--out", type=Path, help="JSONL path; an existing file is resumed")
    ap.add_argument("--rescore", type=Path, help="re-score an existing JSONL, no model calls")
    args = ap.parse_args(argv)

    if args.rescore:
        print(write_report(args.rescore))
        return 0

    # Real env vars win over .env (config.py), so overriding here is enough.
    if args.model:
        os.environ["IV_VISION_MODEL"] = args.model
    if args.local_url:
        os.environ["IV_LOCAL_URL"] = args.local_url
    from insurance_verify.config import get_settings

    model = get_settings().vision_model
    labels = load_labels()
    images = sorted(p for p in CARDS_DIR.glob(f"{args.cards}.png"))
    unlabeled = [p.stem for p in images if p.stem not in labels]
    if unlabeled:
        print(f"no label in evals/ocr_labels.json for: {', '.join(unlabeled)}", file=sys.stderr)
        return 2

    RESULTS_DIR.mkdir(exist_ok=True)
    out = args.out or RESULTS_DIR / f"ocr_{_slug(model)}_{datetime.now():%Y%m%d-%H%M}.jsonl"
    done = {(r["card"], r["run"]) for r in _load_rows(out) if not r.get("error")}
    todo = [(img, run) for run in range(args.runs) for img in images if (img.stem, run) not in done]
    print(f"{model}: {len(todo)} reads to do ({len(done)} already in {out.name})", flush=True)

    with out.open("a") as fh:
        for i, (img, run) in enumerate(todo, 1):
            row = read_card(img, labels[img.stem], run, model)
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            status = row["error"] or (
                "passed" if row["gate_passed"] else "halted: " + ", ".join(row["gate_missing"])
            )
            print(
                f"[{i}/{len(todo)}] {img.stem} run {run}: {row['latency_s']:.0f}s {status}",
                flush=True,
            )

    md = write_report(out)
    print(f"report: {md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
