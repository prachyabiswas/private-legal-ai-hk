"""Tests for dataset/tools/select_model.py: choosing the model."""

import io
from contextlib import nullcontext

import pytest
import select_model
from run_full_benchmark import Saved
from select_model import pick


@pytest.mark.parametrize("a,b,winner", [((40, 5), (38, 9), "b"), ((40, 5), (37, 9), "a"), ((40, 9), (39, 5), "a")])
def test_most_correct_wins_and_speed_decides_within_two_answers(a, b, winner):
    def result(x):
        return {"scores": {"system": {"answers": [x[0], 45]}}, "load": {"per_minute": x[1]}}

    assert pick({"a": result(a), "b": result(b)}, {"a": {"gpu": 100}, "b": {"gpu": 100}}) == winner


@pytest.mark.parametrize("gpu_a,gpu_b,gpu_c,winner", [(99, 100, 100, "c"), (60, 80, 70, "b"), (80, 80, 70, "a")])
def test_only_a_model_that_fits_on_the_graphics_card_wins_or_else_the_largest_share(gpu_a, gpu_b, gpu_c, winner):
    def result(right):
        return {"scores": {"system": {"answers": [right, 45]}}, "load": {"per_minute": 5}}

    checks = {"a": {"gpu": gpu_a}, "b": {"gpu": gpu_b}, "c": {"gpu": gpu_c}, "out": {"failed": "no JSON"}}
    assert pick({"a": result(44), "b": result(20), "c": result(30)}, checks) == winner


def test_a_download_is_tried_again_until_it_works_and_a_model_on_disk_is_not_downloaded(monkeypatch, capsys):
    disk, asked = {"b"}, []

    def pull(model):
        asked.append(model)
        if len(asked) < 3:
            raise OSError("no such host")
        disk.add(model)

    for name, fake in {"MODELS": ["a", "b", "c"], "on_disk": lambda: disk, "pull": pull, "answers": lambda: "0.40"}.items():
        monkeypatch.setattr(select_model, name, fake)
    select_model.download(nullcontext, wait=0)
    assert asked == ["a", "a", "a", "c"] and disk == {"a", "b", "c"}
    assert capsys.readouterr().out.count("no such host") == 2


@pytest.mark.parametrize("last", [b"", b'{"status": "pul', b'{"error": "max retries exceeded"}\n'])
def test_a_download_that_ends_early_is_not_taken_as_complete(monkeypatch, capsys, last):
    lines = b'{"status": "pulling abc", "digest": "sha256:abc", "total": 3000000000, "completed": 1500000000}\n'
    monkeypatch.setattr(select_model, "call", lambda *a, **k: io.BytesIO(lines + last))
    with pytest.raises(select_model.BROKEN):
        select_model.pull("some:model")
    out = capsys.readouterr().out
    assert "some:model" in out and "50% of 3.0 GB" in out


def test_the_dry_run_has_its_own_port(monkeypatch):
    for name in ("PORT", "HOST"):
        monkeypatch.setattr(select_model, name, getattr(select_model, name))
    assert select_model.PORT == 11435  # the long run may be using it at this moment
    select_model.use_free_port()
    assert select_model.PORT != 11435 and select_model.HOST == f"http://127.0.0.1:{select_model.PORT}"
    with select_model.PretendServer():
        assert select_model.answers() == "pretended"


def test_a_stopped_benchmark_goes_on_with_the_answers_it_has(tmp_path):
    first = Saved(tmp_path / "replies.jsonl")
    first.get("q1", lambda: "one")
    first.file.write('["half a li')
    first.file.close()
    again = Saved(tmp_path / "replies.jsonl")
    assert again.get("q1", lambda: "asked twice") == "one" and again.get("q2", lambda: "two") == "two"
    again.file.close()
    third = Saved(tmp_path / "replies.jsonl")
    third.file.close()
    assert sorted(third.mem.values()) == ["one", "two"]
