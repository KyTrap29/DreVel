#!/usr/bin/env python3
"""Deterministic Dealbreaker Detection Evaluation Suite for DreVel (Agent 2).

Runs 30 curated bilingual (EN + SK) reviews—including tricky negations,
clause boundaries, inflections, and non-dealbreaker complaints—against
`drevel.agents.review_analyst.heuristics.detect_dealbreakers`.

Usage:
    python scripts/eval_dealbreakers.py
    python scripts/eval_dealbreakers.py --json
    python scripts/eval_dealbreakers.py --min-f1 0.95
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# Allow running directly without installing editable package
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from drevel.agents.review_analyst.heuristics import detect_dealbreakers  # noqa: E402
from drevel.contracts.reviews import ReviewItem  # noqa: E402


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    lang: str
    text: str
    expected_categories: frozenset[str]
    note: str = ""


EVAL_CASES: tuple[EvalCase, ...] = (
    # --- True Positives: bedbugs ---
    EvalCase("tp-bb-1", "en", "Woke up with bites and found bedbugs on the mattress.", frozenset({"bedbugs"})),
    EvalCase("tp-bb-2", "en", "Severe bed bug infestation in room 204, left immediately.", frozenset({"bedbugs"})),
    EvalCase("tp-bb-3", "sk", "V posteli boli ploštice, hrozný zážitok.", frozenset({"bedbugs"})),
    EvalCase("tp-bb-4", "sk", "Mali sme štípance v posteli a našli sme stopy ploštíc.", frozenset({"bedbugs"})),
    # --- True Positives: mold ---
    EvalCase("tp-mo-1", "en", "Strong smell of black mold all across the bathroom ceiling.", frozenset({"mold"})),
    EvalCase("tp-mo-2", "en", "Heavy mildew and damp walls behind the wardrobe.", frozenset({"mold"})),
    EvalCase("tp-mo-3", "sk", "V sprche bola čierna pleseň a zatuchnutý vzduch.", frozenset({"mold"})),
    EvalCase("tp-mo-4", "sk", "Plesnivá stena v rohu spálne, vôbec neodporúčam.", frozenset({"mold"})),
    # --- True Positives: safety ---
    EvalCase("tp-sa-1", "en", "Our door had a broken lock and felt completely unsafe at night.", frozenset({"safety"})),
    EvalCase("tp-sa-2", "en", "Exposed wiring next to the sink and sparking outlet!", frozenset({"safety"})),
    EvalCase("tp-sa-3", "sk", "Na izbe bol rozbitý zámok a v okolí došlo ku krádeži.", frozenset({"safety"})),
    EvalCase("tp-sa-4", "sk", "Cítili sme únik plynu a zo zásuvky trčiace káble.", frozenset({"safety"})),
    # --- True Positives: hygiene ---
    EvalCase("tp-hy-1", "en", "Saw two cockroaches crawling across the kitchen counter.", frozenset({"hygiene"})),
    EvalCase("tp-hy-2", "en", "Filthy sheets and rodent droppings near the heater.", frozenset({"hygiene"})),
    EvalCase("tp-hy-3", "sk", "V kúpeľni behali šváby a všade bola hnusná špina.", frozenset({"hygiene"})),
    EvalCase("tp-hy-4", "sk", "V pivnici boli potkany a hlodavce pri vchode.", frozenset({"hygiene"})),
    # --- Multi-category & clause-boundary mixed cases ---
    EvalCase(
        "tp-mix-1",
        "en",
        "There were bedbugs in the mattress and mold in the bathroom.",
        frozenset({"bedbugs", "mold"}),
        "multi-category",
    ),
    EvalCase(
        "tp-mix-2",
        "en",
        "No bedbugs at all, however there was black mold in the shower.",
        frozenset({"mold"}),
        "negation + clause break",
    ),
    EvalCase(
        "tp-mix-3",
        "sk",
        "Žiadne ploštice sme nevideli, ale na strope bola pleseň.",
        frozenset({"mold"}),
        "SK negation + clause break",
    ),
    # --- True Negatives: explicit negations (must NOT false-positive!) ---
    EvalCase("tn-neg-1", "en", "Spotless hotel, no bedbugs and no mold anywhere.", frozenset(), "EN negation"),
    EvalCase("tn-neg-2", "en", "Completely free of cockroaches and zero rats, very clean.", frozenset(), "EN negation"),
    EvalCase("tn-neg-3", "en", "Safe neighborhood, never felt unsafe walking back.", frozenset(), "EN negation"),
    EvalCase("tn-neg-4", "sk", "Čistá izba, žiadne ploštice ani pleseň.", frozenset(), "SK negation"),
    EvalCase("tn-neg-5", "sk", "Bez plesne, bez švábov, super pomer ceny a kvality.", frozenset(), "SK negation"),
    EvalCase("tn-neg-6", "sk", "Nikdy tu neboli potkany, všetko bolo moderné a čisté.", frozenset(), "SK negation"),
    # --- True Negatives: ordinary complaints (NOT hard dealbreakers) ---
    EvalCase("tn-ord-1", "en", "Small room and slightly noisy street, breakfast was average.", frozenset(), "ordinary con"),
    EvalCase("tn-ord-2", "en", "Slow Wi-Fi and expensive parking, otherwise pleasant staff.", frozenset(), "ordinary con"),
    EvalCase("tn-ord-3", "sk", "Malá izba, slabšie raňajky a hlučná ulica, ale čisto.", frozenset(), "ordinary con"),
    EvalCase("tn-ord-4", "sk", "Výborná poloha pri metre, milá recepcia, tichá noc.", frozenset(), "positive"),
    EvalCase("tn-ord-5", "en", "Great value for money, close to Termini station, very clean.", frozenset(), "positive"),
)


def evaluate_suite() -> dict[str, object]:
    tp = fp = fn = tn = 0
    per_cat: dict[str, dict[str, int]] = {
        cat: {"tp": 0, "fp": 0, "fn": 0}
        for cat in ("bedbugs", "mold", "safety", "hygiene")
    }
    failures: list[dict[str, object]] = []

    for case in EVAL_CASES:
        flags = detect_dealbreakers(
            [ReviewItem(source="eval", text=case.text, review_date=date(2026, 10, 1))]
        )
        predicted = frozenset(f.category.value for f in flags)

        # Case-level binary dealbreaker detection (any dealbreaker vs clean)
        exp_pos = bool(case.expected_categories)
        pred_pos = bool(predicted)
        if exp_pos and pred_pos:
            tp += 1
        elif not exp_pos and pred_pos:
            fp += 1
        elif exp_pos and not pred_pos:
            fn += 1
        else:
            tn += 1

        # Category-level precision/recall
        for cat in per_cat:
            in_exp = cat in case.expected_categories
            in_pred = cat in predicted
            if in_exp and in_pred:
                per_cat[cat]["tp"] += 1
            elif not in_exp and in_pred:
                per_cat[cat]["fp"] += 1
            elif in_exp and not in_pred:
                per_cat[cat]["fn"] += 1

        if predicted != case.expected_categories:
            failures.append(
                {
                    "case_id": case.case_id,
                    "expected": sorted(case.expected_categories),
                    "predicted": sorted(predicted),
                    "text": case.text,
                }
            )

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    exact_match = (len(EVAL_CASES) - len(failures)) / len(EVAL_CASES)

    cat_metrics: dict[str, dict[str, float | int]] = {}
    for cat, counts in per_cat.items():
        c_tp, c_fp, c_fn = counts["tp"], counts["fp"], counts["fn"]
        c_p = c_tp / (c_tp + c_fp) if (c_tp + c_fp) else 1.0
        c_r = c_tp / (c_tp + c_fn) if (c_tp + c_fn) else 1.0
        c_f1 = (2 * c_p * c_r / (c_p + c_r)) if (c_p + c_r) else 0.0
        cat_metrics[cat] = {
            "tp": c_tp,
            "fp": c_fp,
            "fn": c_fn,
            "precision": round(c_p, 4),
            "recall": round(c_r, 4),
            "f1": round(c_f1, 4),
        }

    return {
        "total_cases": len(EVAL_CASES),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "false_positive_rate": round(fpr, 4),
        "exact_category_match": round(exact_match, 4),
        "per_category": cat_metrics,
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate DreVel dealbreaker detection accuracy.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    parser.add_argument("--min-f1", type=float, default=0.0, help="Fail with exit code 1 if F1 < min-f1.")
    args = parser.parse_args()

    summary = evaluate_suite()
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"DreVel Dealbreaker Eval ({summary['total_cases']} EN/SK reviews)")
        print(
            f"Overall: Precision={summary['precision']:.2%} | "
            f"Recall={summary['recall']:.2%} | F1={summary['f1']:.2%} | "
            f"FPR={summary['false_positive_rate']:.2%} | "
            f"Exact Category Match={summary['exact_category_match']:.2%}"
        )
        print("\n| Category | TP | FP | FN | Precision | Recall | F1 |")
        print("|---|---:|---:|---:|---:|---:|---:|")
        per_cat = summary["per_category"]
        assert isinstance(per_cat, dict)
        for cat, m in per_cat.items():
            print(
                f"| {cat} | {m['tp']} | {m['fp']} | {m['fn']} | "
                f"{m['precision']:.0%} | {m['recall']:.0%} | {m['f1']:.0%} |"
            )
        if summary["failures"]:
            print("\nMismatches:")
            for fail in summary["failures"]:  # type: ignore[attr-defined]
                print(f"  - {fail}")

    if float(summary["f1"]) < args.min_f1:  # type: ignore[arg-type]
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
