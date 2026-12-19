"""Lab 3: Foundry cloud evaluation, model-target workflow (azure_ai_target_completions + azure_ai_model).

One eval definition, two runs on the same dataset: model-router vs a baseline deployment.
The judge must be a regular deployment; model-router is supported ONLY as an evaluation target.

    .venv\\Scripts\\python week1/03-cloud-eval/run_eval.py --dry-run
    .venv\\Scripts\\python week1/03-cloud-eval/run_eval.py --limit 4
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.clients import get_openai_client, get_project_client
from shared.config import OUTPUTS_DIR, Settings, load_settings
from shared.stats import load_summary_from_csv, select_prompts

PROMPTS = Path(__file__).resolve().parents[1] / "02-model-compare" / "prompts.jsonl"

# Regions listed for risk & safety evaluators in
# https://learn.microsoft.com/azure/foundry/concepts/evaluation-regions-limits-virtual-network
SAFETY_REGIONS = {
    "brazilsouth", "canadacentral", "canadaeast", "centralus", "eastus", "eastus2", "northcentralus",
    "southcentralus", "westcentralus", "westus", "westus3", "francecentral", "germanywestcentral",
    "italynorth", "norwayeast", "polandcentral", "spaincentral", "swedencentral", "switzerlandnorth",
    "switzerlandwest", "westeurope", "australiaeast",
}
# Both spellings: Azure services report "cancelled", OpenAI types use "canceled".
TERMINAL = ("completed", "failed", "canceled", "cancelled")


def build_eval_spec(judge: str, include_safety: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """data_source_config + testing_criteria. `sample.output_text` is the target's generated reply."""
    data_source_config = {
        "type": "custom",
        "item_schema": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "category": {"type": "string"}, "query": {"type": "string"}},
            "required": ["query"],
        },
        "include_sample_schema": True,  # exposes {{sample.*}} to data_mapping
    }
    mapping = {"query": "{{item.query}}", "response": "{{sample.output_text}}"}

    def judged(name: str) -> dict[str, Any]:
        return {
            "type": "azure_ai_evaluator",
            "name": name,
            "evaluator_name": f"builtin.{name}",
            "initialization_parameters": {"model": judge},  # LLM-as-judge deployment
            "data_mapping": mapping,
        }

    criteria = [judged("coherence"), judged("fluency"), judged("relevance")]
    if include_safety:
        # Service-hosted safety model: no judge deployment, hence no initialization_parameters.
        criteria.append(
            {"type": "azure_ai_evaluator", "name": "violence", "evaluator_name": "builtin.violence", "data_mapping": mapping}
        )
    return data_source_config, criteria


def build_run_data_source(dataset_id: str, model: str) -> dict[str, Any]:
    return {
        "type": "azure_ai_target_completions",
        "source": {"type": "file_id", "id": dataset_id},
        "input_messages": {
            "type": "template",
            "template": [
                {"type": "message", "role": "user", "content": {"type": "input_text", "text": "{{item.query}}"}}
            ],
        },
        "target": {
            "type": "azure_ai_model",
            "model": model,
            "sampling_params": {"top_p": 1.0, "max_completion_tokens": 2048},
        },
    }


def write_dataset(limit: int | None) -> Path:
    prompts = select_prompts([json.loads(x) for x in PROMPTS.read_text(encoding="utf-8").splitlines() if x.strip()], limit)
    OUTPUTS_DIR.mkdir(exist_ok=True)
    path = OUTPUTS_DIR / "eval-dataset.jsonl"
    path.write_text("\n".join(json.dumps(p) for p in prompts) + "\n", encoding="utf-8")
    return path


def wait_for_runs(client, eval_id: str, run_ids: dict[str, str], interval: int, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    runs: dict[str, Any] = {}
    while True:
        for label, rid in run_ids.items():
            if label in runs:
                continue
            run = client.evals.runs.retrieve(run_id=rid, eval_id=eval_id)
            if run.status in TERMINAL:
                runs[label] = run
        if len(runs) == len(run_ids):
            return runs
        if time.monotonic() > deadline:
            for label, rid in run_ids.items():
                if label not in runs:
                    client.evals.runs.cancel(run_id=rid, eval_id=eval_id)
            raise TimeoutError(f"runs did not finish in {timeout}s; canceled the rest")
        pending = [k for k in run_ids if k not in runs]
        print(f"  waiting on {pending} ...")
        time.sleep(interval)


def mean_scores(client, eval_id: str, run_id: str) -> dict[str, float]:
    """Mean raw score per criterion from output items (pass-rates alone hide score shifts)."""
    acc: dict[str, list[float]] = defaultdict(list)
    for item in client.evals.runs.output_items.list(run_id=run_id, eval_id=eval_id):
        for r in item.to_dict().get("results") or []:
            if isinstance(r.get("score"), (int, float)):
                acc[r.get("name", "?")].append(float(r["score"]))
    return {k: sum(v) / len(v) for k, v in acc.items()}


def summarize_run(client, eval_id: str, label: str, run) -> dict[str, Any]:
    d = run.to_dict()
    # Optional fields: omitted by the service when unavailable (e.g. non-Global-Standard deployments).
    return {
        "label": label,
        "run_id": run.id,
        "status": run.status,
        "report_url": d.get("report_url"),
        "error": d.get("error"),
        "result_counts": d.get("result_counts"),
        "per_testing_criteria_results": d.get("per_testing_criteria_results"),
        "mean_scores": mean_scores(client, eval_id, run.id) if run.status == "completed" else {},
        "latency_target": (d.get("latency") or {}).get("target"),
        "estimated_cost_target": (d.get("estimated_cost") or {}).get("target"),
    }


def print_report(summaries: list[dict[str, Any]]) -> None:
    for s in summaries:
        print(f"\n=== {s['label']}  run={s['run_id']}  status={s['status']} ===")
        if s["error"]:
            print(f"  error: {s['error']}")
        print(f"  result_counts: {s['result_counts']}")
        for c in s["per_testing_criteria_results"] or []:
            name = c.get("testing_criteria", c.get("name"))
            score = s["mean_scores"].get(name)
            print(f"  {name:<12} passed={c.get('passed')} failed={c.get('failed')}  mean_score={'-' if score is None else f'{score:.2f}'}")
        lat = s["latency_target"]
        print("  target latency:", f"p50={lat['p50_ms']:.0f}ms p95={lat['p95_ms']:.0f}ms n={lat.get('sample_count')}" if lat else "not reported")
        cost = s["estimated_cost_target"]
        if cost:
            print(f"  est. target cost: {cost.get('estimated_cost')} {cost.get('currency')} completeness={cost.get('completeness')}")
            for mc in cost.get("model_costs") or []:
                print(f"    {mc.get('model_name')}: {mc.get('estimated_cost')} (prompt={mc.get('prompt_tokens')} cached={mc.get('cached_tokens')} completion={mc.get('completion_tokens')})")
            if cost.get("unpriced_models"):
                print(f"    unpriced: {cost['unpriced_models']}")
        else:
            print("  est. target cost: not reported")


def print_client_vs_platform(summaries: list[dict[str, Any]], mapping: dict[str, str]) -> None:
    csvs = sorted(OUTPUTS_DIR.glob("compare-*.csv"))
    if not csvs:
        print("\n(no step-2 CSV in week1/outputs; skipping client-vs-platform latency comparison)")
        return
    client_side = load_summary_from_csv(csvs[-1])
    print(f"\n=== Latency: client-side streaming total ({csvs[-1].name}) vs platform-reported target latency ===")
    for s in summaries:
        cs = client_side.get(mapping[s["label"]])
        lat = s["latency_target"]
        c = f"p50={cs['total_p50']:.0f}ms p95={cs['total_p95']:.0f}ms" if cs and cs["total_p50"] is not None else "n/a"
        p = f"p50={lat['p50_ms']:.0f}ms p95={lat['p95_ms']:.0f}ms" if lat else "n/a"
        print(f"  {s['label']:<10} client: {c:<28} platform: {p}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print the eval definition and exit (no Azure calls)")
    ap.add_argument("--limit", type=int, help="use only N prompts")
    ap.add_argument("--baseline", help="baseline deployment (default: WEEK1_MODEL_DEFAULT)")
    ap.add_argument("--router", help="router deployment (default: WEEK1_MODEL_ROUTER)")
    ap.add_argument("--judge", help="judge deployment (default: WEEK1_MODEL_JUDGE)")
    ap.add_argument("--region", default="eastus2", help="project region, used only to gate safety evaluators")
    ap.add_argument("--no-safety", action="store_true", help="skip the safety evaluator")
    ap.add_argument("--poll-interval", type=int, default=10)
    ap.add_argument("--timeout", type=int, default=1800, help="seconds before canceling runs")
    args = ap.parse_args()

    settings: Settings = load_settings()
    baseline = args.baseline or settings.model_default
    router = args.router or settings.model_router
    judge = args.judge or settings.model_judge
    if judge == router:
        ap.error("model-router can't be the judge; it is supported only as an evaluation target")

    include_safety = not args.no_safety and args.region.lower() in SAFETY_REGIONS
    if not args.no_safety and not include_safety:
        print(f"Skipping safety evaluator: region {args.region!r} not in the documented safety-evaluator regions.")

    dsc, criteria = build_eval_spec(judge, include_safety)
    targets = {"router": router, "baseline": baseline}
    if args.dry_run:
        print(json.dumps({"data_source_config": dsc, "testing_criteria": criteria,
                          "runs": {k: build_run_data_source("<dataset-id>", v) for k, v in targets.items()}}, indent=2))
        return 0

    project = get_project_client(settings)
    client = get_openai_client(settings, project)

    ds_path = write_dataset(args.limit)
    version = datetime.now().strftime("%Y%m%d%H%M%S")  # new immutable version per run
    dataset_id = project.datasets.upload_file(name="week1-prompts", version=version, file_path=str(ds_path)).id
    print(f"Uploaded dataset week1-prompts:{version}")

    ev = client.evals.create(name="week1-router-vs-baseline", data_source_config=dsc, testing_criteria=criteria)
    run_ids = {}
    for label, model in targets.items():
        run = client.evals.runs.create(eval_id=ev.id, name=f"week1-{label}-{model}", data_source=build_run_data_source(dataset_id, model))
        run_ids[label] = run.id
        print(f"Started {label} run {run.id} (target={model})")

    runs = wait_for_runs(client, ev.id, run_ids, args.poll_interval, args.timeout)
    summaries = [summarize_run(client, ev.id, label, runs[label]) for label in targets]
    print_report(summaries)
    print_client_vs_platform(summaries, targets)

    out = OUTPUTS_DIR / f"cloud-eval-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps({"eval_id": ev.id, "judge": judge, "targets": targets, "runs": summaries}, indent=2, default=str), encoding="utf-8")
    print(f"\nWrote {out}")
    return 0 if all(s["status"] == "completed" for s in summaries) else 1


if __name__ == "__main__":
    raise SystemExit(main())
