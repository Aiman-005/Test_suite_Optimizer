"""Fast, explainable optimizer selection using saved benchmark data."""

import csv
import math
import statistics
from pathlib import Path


AUTOMATIC_ALGORITHM = "Automatic (Fast Intelligent Agent)"


def _read_rows(path):
    try:
        with Path(path).open("r", newline="", encoding="utf-8") as file:
            return list(csv.DictReader(file))
    except (OSError, UnicodeError, csv.Error):
        return []


def _number(row, column):
    try:
        value = float(row[column])
    except (KeyError, TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _is_feasible(value):
    return str(value).strip().casefold() in {"true", "1", "yes"}


def _benchmark_candidate(row, budget, benchmark_fraction=None):
    selected_time = _number(row, "selected_execution_time")
    coverage = _number(row, "coverage_percentage")
    selected_tests = _number(row, "selected_tests")
    runtime = _number(row, "optimizer_runtime_seconds")
    mutants = _number(row, "mutants_caught_percentage")

    if (
        not _is_feasible(row.get("feasible"))
        or selected_time is None
        or selected_time < 0
        or selected_time > budget + 1e-9
        or coverage is None
        or not 0 <= coverage <= 100
        or selected_tests is None
        or selected_tests < 0
        or (mutants is not None and not 0 <= mutants <= 100)
        or (runtime is not None and runtime < 0)
    ):
        return None

    return {
        "algorithm": row.get("optimizer", ""),
        "selected_tests": selected_tests,
        "selected_execution_time": selected_time,
        "coverage_percentage": coverage,
        "mutants_caught_percentage": mutants,
        "optimizer_runtime_seconds": runtime,
        "benchmark_budget_fraction": benchmark_fraction,
    }


def _aggregate_candidates(rows, budget, benchmark_fraction):
    grouped = {}
    for row in rows:
        candidate = _benchmark_candidate(row, budget, benchmark_fraction)
        if candidate is not None and candidate["algorithm"]:
            grouped.setdefault(candidate["algorithm"], []).append(candidate)

    candidates = []
    for algorithm, samples in grouped.items():
        mutation_scores = [
            item["mutants_caught_percentage"]
            for item in samples
            if item["mutants_caught_percentage"] is not None
        ]
        runtimes = [
            item["optimizer_runtime_seconds"]
            for item in samples
            if item["optimizer_runtime_seconds"] is not None
        ]
        candidates.append({
            "algorithm": algorithm,
            "selected_tests": statistics.mean(
                item["selected_tests"] for item in samples
            ),
            "selected_execution_time": statistics.mean(
                item["selected_execution_time"] for item in samples
            ),
            "coverage_percentage": statistics.mean(
                item["coverage_percentage"] for item in samples
            ),
            "mutants_caught_percentage": (
                statistics.mean(mutation_scores) if mutation_scores else None
            ),
            "optimizer_runtime_seconds": (
                statistics.mean(runtimes) if runtimes else None
            ),
            "benchmark_budget_fraction": benchmark_fraction,
        })
    return candidates


def _candidate_rank(candidate):
    coverage = candidate["coverage_percentage"]
    mutants = candidate["mutants_caught_percentage"]
    quality = (coverage + mutants) / 2 if mutants is not None else coverage
    return (
        quality,
        coverage,
        mutants if mutants is not None else -1,
        -candidate["selected_tests"],
        -candidate["selected_execution_time"],
        -(
            candidate["optimizer_runtime_seconds"]
            if candidate["optimizer_runtime_seconds"] is not None
            else float("inf")
        ),
    )


def _recommendation_from_benchmarks(
    project_name, budget, budget_fraction, results_dir
):
    results_dir = Path(results_dir)
    sweep_rows = _read_rows(results_dir / "budget_sweep.csv")
    project_rows = [
        row for row in sweep_rows
        if str(row.get("project", "")).strip().casefold()
        == str(project_name).strip().casefold()
    ]

    fractions = sorted({
        fraction
        for row in project_rows
        if (fraction := _number(row, "budget_fraction")) is not None
        and fraction > 0
        and fraction <= budget_fraction + 1e-9
    }, reverse=True)

    for fraction in fractions:
        fraction_rows = [
            row for row in project_rows
            if _number(row, "budget_fraction") == fraction
        ]
        candidates = _aggregate_candidates(
            fraction_rows, budget, fraction
        )

        if abs(fraction - 0.5) <= 1e-9:
            combined_rows = _read_rows(
                results_dir / "combined_benchmark.csv"
            )
            for row in combined_rows:
                if (
                    str(row.get("project", "")).strip().casefold()
                    == str(project_name).strip().casefold()
                    and row.get("optimizer") == "Uniform-Cost Search"
                ):
                    candidate = _benchmark_candidate(
                        row, budget, benchmark_fraction=0.5
                    )
                    if candidate is not None:
                        candidates.append(candidate)

        if not candidates:
            continue

        best = max(candidates, key=_candidate_rank)
        mutants = best["mutants_caught_percentage"]
        if mutants is None:
            reason = (
                "Selected from feasible cached results for this project and "
                "budget range. No mutant score was available for this result, "
                "so its ranking used coverage; test count, test time, and "
                "optimizer runtime are tie-breakers."
            )
        else:
            reason = (
                "Highest combined coverage and mutant-detection score among "
                "feasible cached results for this project and budget range; "
                "ties use higher coverage, fewer tests, lower test time, then "
                "lower optimizer runtime."
            )
        return {
            "algorithm": best["algorithm"],
            "reason": reason,
            "benchmark_based": True,
            "benchmark_budget_fraction": fraction,
            "metrics": best,
        }
    return None


def _profile_recommendation(suite, budget_fraction):
    test_count = len(suite.tests)
    coverage_entries = sum(len(suite.coverage[test]) for test in suite.tests)
    coverable_lines = suite.total_coverable_lines()
    overlap = (
        max(0.0, 1.0 - coverable_lines / coverage_entries)
        if coverage_entries
        else 0.0
    )

    if budget_fraction <= 0.10 or test_count > 200:
        algorithm = "Greedy"
        strategy = (
            "a fast marginal-coverage-per-second strategy for a tight "
            "budget or large suite"
        )
    elif budget_fraction >= 0.25 and overlap >= 0.45 and test_count <= 200:
        algorithm = "Hill Climbing"
        strategy = (
            "local search to refine a feasible selection in a suite with "
            "substantial coverage overlap and budget headroom"
        )
    elif budget_fraction >= 0.50 and test_count <= 100:
        algorithm = "Simulated Annealing"
        strategy = (
            "neighborhood exploration for a compact suite with a relatively "
            "large budget"
        )
    else:
        algorithm = "Greedy"
        strategy = (
            "a fast marginal-coverage-per-second strategy when the suite "
            "profile does not support a reliable search-based choice"
        )

    return {
        "algorithm": algorithm,
        "reason": (
            f"No comparable feasible benchmark matched this project and "
            f"budget. The profile favors {strategy}, based on the suite's "
            f"{test_count} tests and {overlap:.1%} coverage overlap. This is "
            "a profile-based fallback, not a measured benchmark ranking."
        ),
        "benchmark_based": False,
        "benchmark_budget_fraction": None,
        "metrics": None,
    }


def recommend_algorithm(project_name, suite, budget, results_dir):
    """Recommend one existing optimizer without running any optimizers."""
    if not isinstance(budget, (int, float)) or not math.isfinite(budget) or budget <= 0:
        raise ValueError("Budget must be a positive finite number.")

    suite_time = suite.time_of(suite.tests)
    budget_fraction = min(budget / suite_time, 1.0) if suite_time > 0 else 0.0
    recommendation = _recommendation_from_benchmarks(
        project_name, budget, budget_fraction, results_dir
    )
    if recommendation is not None:
        return recommendation
    return _profile_recommendation(suite, budget_fraction)


def mutant_detection_percentage(selected_tests, project_name, data_dir):
    """Return the detectable-mutant score when a matching kill matrix exists."""
    path = Path(data_dir) / f"{str(project_name).strip().casefold()}_kill_matrix.csv"
    rows = _read_rows(path)
    if not rows or not {"mutant_id", "test_node_id"}.issubset(rows[0]):
        return None

    kills_by_test = {}
    for row in rows:
        mutant = str(row.get("mutant_id", "")).strip()
        test = str(row.get("test_node_id", "")).strip()
        if mutant and test:
            kills_by_test.setdefault(test, set()).add(mutant)

    detectable = set().union(*kills_by_test.values()) if kills_by_test else set()
    if not detectable:
        return None

    caught = set()
    for test in selected_tests:
        caught.update(kills_by_test.get(test, set()))
    return 100 * len(caught & detectable) / len(detectable)
