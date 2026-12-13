import csv

import pytest

from src.algorithms.selection_agent import (
    mutant_detection_percentage,
    recommend_algorithm,
)
from src.core.test_suite import TestSuite


def make_suite(durations, coverage):
    tests = list(durations)
    return TestSuite(tests, durations, coverage)


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def benchmark_row(
    project,
    fraction,
    optimizer,
    coverage,
    mutants,
    selected_tests=2,
    selected_time=2.0,
    feasible=True,
    runtime=0.1,
):
    return {
        "project": project,
        "budget_fraction": fraction,
        "optimizer": optimizer,
        "seed": 1,
        "coverage_percentage": coverage,
        "mutants_caught_percentage": mutants,
        "selected_tests": selected_tests,
        "selected_execution_time": selected_time,
        "feasible": feasible,
        "optimizer_runtime_seconds": runtime,
    }


def test_recommendation_uses_project_budget_and_feasible_benchmark_rows(tmp_path):
    rows = [
        benchmark_row("Example", 0.2, "Greedy", 80, 70),
        benchmark_row("Example", 0.2, "Hill Climbing", 85, 90, runtime=0.3),
        benchmark_row("Example", 0.2, "Random Selection", 100, 100, feasible=False),
        benchmark_row("Example", 0.2, "Simulated Annealing", 100, 100, selected_time=3.0),
        benchmark_row("Example", 0.5, "Simulated Annealing", 99, 99),
        benchmark_row("Other", 0.2, "Simulated Annealing", 100, 100),
    ]
    write_csv(tmp_path / "budget_sweep.csv", rows)
    suite = make_suite(
        {"test_a": 2.5, "test_b": 2.5, "test_c": 2.5, "test_d": 2.5},
        {name: {"line"} for name in ("test_a", "test_b", "test_c", "test_d")},
    )

    result = recommend_algorithm("Example", suite, 2.5, tmp_path)

    assert result["algorithm"] == "Hill Climbing"
    assert result["benchmark_based"] is True
    assert result["benchmark_budget_fraction"] == pytest.approx(0.2)
    assert result["metrics"]["coverage_percentage"] == pytest.approx(85)
    assert result["metrics"]["mutants_caught_percentage"] == pytest.approx(90)
    assert "85.0%" not in result["reason"]


def test_benchmark_ties_use_test_count_and_optimizer_runtime(tmp_path):
    rows = [
        benchmark_row(
            "Example", 0.5, "Greedy", 90, 90,
            selected_tests=1, selected_time=2.0, runtime=0.5,
        ),
        benchmark_row(
            "Example", 0.5, "Hill Climbing", 90, 90,
            selected_tests=2, selected_time=1.0, runtime=0.01,
        ),
        benchmark_row(
            "Example", 0.5, "Simulated Annealing", 90, 90,
            selected_tests=1, selected_time=2.0, runtime=0.1,
        ),
    ]
    write_csv(tmp_path / "budget_sweep.csv", rows)
    suite = make_suite(
        {"test_a": 1.0, "test_b": 1.0, "test_c": 1.0, "test_d": 1.0},
        {name: {"line"} for name in ("test_a", "test_b", "test_c", "test_d")},
    )

    result = recommend_algorithm("Example", suite, 2.0, tmp_path)

    assert result["algorithm"] == "Simulated Annealing"


def test_profile_fallback_adapts_to_budget_and_coverage_overlap(tmp_path):
    suite = make_suite(
        {f"test_{index}": 1.0 for index in range(4)},
        {
            "test_0": {"a", "b", "u0"},
            "test_1": {"a", "b", "u1"},
            "test_2": {"a", "b", "u2"},
            "test_3": {"a", "b", "u3"},
        },
    )

    tight = recommend_algorithm("NewProject", suite, 0.4, tmp_path)
    roomy = recommend_algorithm("NewProject", suite, 2.0, tmp_path)

    assert tight["algorithm"] == "Greedy"
    assert roomy["algorithm"] == "Hill Climbing"
    assert tight["benchmark_based"] is False
    assert "profile-based fallback" in roomy["reason"]


def test_profile_fallback_can_choose_simulated_annealing(tmp_path):
    suite = make_suite(
        {"test_a": 1.0, "test_b": 1.0, "test_c": 1.0},
        {"test_a": {"a"}, "test_b": {"b"}, "test_c": {"c"}},
    )

    result = recommend_algorithm("Unmatched", suite, 2.0, tmp_path)

    assert result["algorithm"] == "Simulated Annealing"
    assert result["benchmark_based"] is False


def test_mutant_detection_uses_matching_existing_kill_matrix(tmp_path):
    write_csv(
        tmp_path / "example_kill_matrix.csv",
        [
            {"mutant_id": "M1", "test_node_id": "test_a"},
            {"mutant_id": "M2", "test_node_id": "test_b"},
            {"mutant_id": "M2", "test_node_id": "test_a"},
        ],
    )

    assert mutant_detection_percentage(["test_a"], "Example", tmp_path) == 100
    assert mutant_detection_percentage([], "Example", tmp_path) == 0
    assert mutant_detection_percentage(["test_a"], "missing", tmp_path) is None


def test_recommendation_rejects_invalid_budget(tmp_path):
    suite = make_suite({"test_a": 1.0}, {"test_a": {"line"}})

    with pytest.raises(ValueError, match="positive finite"):
        recommend_algorithm("Example", suite, 0, tmp_path)
