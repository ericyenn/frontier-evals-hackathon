"""Shared runner: plays cases through sessions with limited concurrency. Resumable: a run whose
timeline already exists is skipped (pass --retry-invalid to redo harness/provider failures)."""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed

from .config import RUNS, load_cases, load_config, load_offers
from .env import episode_id, run_episode
from .models import slug


def parse_args(kind: str) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=f"Run HeardBench {kind} episodes.")
    p.add_argument("--models", help="comma-separated provider:model specs (default: config.yaml)")
    if kind == "text":
        p.add_argument("--arms", help="comma-separated text arms (default: config.yaml)")
    p.add_argument("--seeds", type=int, help="runs per case (default: config repeats)")
    p.add_argument("--rules", help="comma-separated on/off (default: config.yaml)")
    p.add_argument("--cuts", help="only these cut conditions, comma-separated")
    p.add_argument("--limit", type=int, help="only the first N cases (after --cuts)")
    p.add_argument("--concurrency", type=int)
    p.add_argument("--retry-invalid", action="store_true")
    return p.parse_args()


def run_all(kind: str, make_session, arms: list[str], args: argparse.Namespace, cfg: dict) -> None:
    """make_session(model_spec, arm) -> a fresh session for one episode."""
    offers = load_offers()
    cases = load_cases()
    if args.cuts:
        cases = [c for c in cases if c["cut"] in args.cuts.split(",")]
    if args.limit:
        cases = cases[: args.limit]
    models = args.models.split(",") if args.models else cfg["models"][kind]
    rules = [r == "on" for r in args.rules.split(",")] if args.rules else cfg["rules"]
    seeds = range(args.seeds or cfg["repeats"])
    jobs = []
    for model in models:
        out_dir = RUNS / slug(model)
        out_dir.mkdir(parents=True, exist_ok=True)
        for arm in arms:
            for rule in rules:
                for case in cases:
                    for seed in seeds:
                        path = out_dir / f"{episode_id(case, arm, rule, seed)}.json"
                        if path.exists() and not (args.retry_invalid and json.loads(path.read_text())["status"] != "ok"):
                            continue
                        jobs.append((model, arm, rule, case, seed, path))
    print(f"{len(jobs)} episodes to run ({len(models)} models x {len(arms)} arms x {len(rules)} rule settings "
          f"x {len(cases)} cases x {len(seeds)} seeds, existing runs skipped)")

    def work(job):
        model, arm, rule, case, seed, path = job
        session = make_session(model, arm)
        timeline = run_episode(case, offers[case["offer_id"]], session, cfg, model=model, arm=arm, rule=rule, seed=seed)
        path.write_text(json.dumps(timeline, indent=1, ensure_ascii=False))
        return timeline

    done = invalid = 0
    with ThreadPoolExecutor(max_workers=args.concurrency or cfg["concurrency"]) as pool:
        for future in as_completed([pool.submit(work, j) for j in jobs]):
            timeline = future.result()
            done += 1
            if timeline["status"] != "ok":
                invalid += 1
                print(f"  INVALID {timeline['episode_id']}: {timeline['error']}")
            if done % 25 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)} done, {invalid} invalid")
