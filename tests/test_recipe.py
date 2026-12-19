import json
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.aws import group_words, speech
from backend.config import ROOT, Settings
from backend.engines import adapt_gpu
from backend.models import ClipError
from backend.recipe import draft, ingredients, parse_notes
from backend.store import Store
from ml.src.align import align


def test_original_classifier():
    data = json.loads((ROOT / "ml/data/sample_input.json").read_text())
    model = json.loads((ROOT / "ml/models/model.json").read_text())
    expected = json.loads((ROOT / "ml/results/sample_matches.json").read_text())
    actual = align(data["segments"], data["frames"], model)
    assert actual[0]["frame"]["frame_key"] == "b.jpg"
    assert actual[1]["status"] == "unmatched"
    assert actual[0]["score"] == pytest.approx(expected[0]["score"])


def test_candidate_is_linked_to_source_not_a_fake_confidence():
    data = json.loads((ROOT / "ml/data/sample_input.json").read_text())
    r = draft(
        "X",
        data["segments"],
        40,
        data["frames"],
        actions=[{"ids": [0], "instruction": "Add ghee."}],
    )
    assert r["steps"][0]["moment"] == 6 and r["sources"][0]["matched"]
    assert r["sources"][0]["flags"]
    assert r["ingredients"][0]["amount"] == ""


@pytest.mark.parametrize(
    "bad",
    ["", "00:08 Add milk", "00:05 A\n00:04 B", "xx:xx Go", "00:60 bad", "00:00 Test\n00:00 Test"],
)
def test_bad_timestamps(bad):
    with pytest.raises(ClipError):
        parse_notes(bad, 8)


@pytest.mark.parametrize(
    "text,value",
    [
        ("Add 1/2 cup of milk.", "1/2 cup"),
        ("Add 1 1/2 cups milk.", "1 1/2 cups"),
        ("Add milk, then add 2 cups of milk.", ""),
        ("Add 2 cups milk. Stir the milk.", "2 cups"),
        ("Add less than 1 cup milk.", ""),
        ("A little milk.", ""),
        ("Add 2 cups milk, add more milk.", ""),
    ],
)
def test_amounts(text, value):
    assert ingredients([{"text": text}]) == [{"name": "milk", "amount": value}]


def test_no_hallucinated_number():
    r = draft(
        "X",
        parse_notes("00:00 Add ghee", 2),
        2,
        actions=[{"ids": [0], "instruction": "Add 18 tbsp ghee."}],
    )
    assert r["steps"][0]["instruction"] == "Add ghee"
    assert "Number missing" in r["sources"][0]["flags"][0]


def test_gpu_conflict_kept_separate(tmp_path):
    source = ROOT / "ml/results"
    recipe = json.loads((source / "recipe.json").read_text())
    seg = [{"text": "Test", "start_s": i * 4, "end_s": (i + 1) * 4} for i in range(7)]
    seg[3]["text"] = "Add 2 tsp wheat flour."
    (tmp_path / "evidence.json").write_text(json.dumps({"segments": seg, "frames": []}))
    (tmp_path / "checks.json").write_bytes((source / "checks.json").read_bytes())
    result = adapt_gpu(tmp_path, recipe, 36, "")
    assert result["ingredients"][1]["amount"] == ""
    assert result["checks"][1]["screen"] == "2 tbsp"
    assert any("Confirm the unit" in warning for s in result["sources"] for warning in s["flags"])


def test_aws_word_timing():
    def word(t, w):
        return {
            "start_time": str(t),
            "end_time": str(t + 0.25),
            "alternatives": [{"content": w}],
            "type": "pronunciation",
        }

    rows = [
        word(0, "Add"),
        word(0.4, "milk"),
        {"type": "punctuation", "alternatives": [{"content": "."}]},
        word(1, "Stir"),
    ]
    assert group_words(rows) == [
        {"text": "Add milk.", "start_s": 0.0, "end_s": 0.65},
        {"text": "Stir", "start_s": 1.0, "end_s": 1.25},
    ]


@pytest.mark.parametrize("state", ["COMPLETED", "FAILED"])
def test_cloud_cleanup(state):
    s3, client = Mock(), Mock()
    client.get_transcription_job.return_value = {
        "TranscriptionJob": {"TranscriptionJobStatus": state}
    }
    s3.get_object.return_value = {"Body": BytesIO(b'{"results":{"items":[]}}')}

    def run():
        return speech(s3, client, "bucket", Path("x.wav"), "hi")

    if state == "FAILED":
        with pytest.raises(ClipError):
            run()
    else:
        assert run() == []
    assert client.start_transcription_job.call_args.kwargs["LanguageCode"] == "hi-IN"
    assert s3.delete_object.call_count == 2
    client.delete_transcription_job.assert_called_once()


def test_cloud_requires_access_password():
    with pytest.raises(ValueError):
        Settings(engine="aws", bucket="b", model="m", password="")


def test_restart_and_expiry(tmp_path):
    db = Store(tmp_path)
    db.start()
    db.enqueue("a", "user", "First", "", {})
    db.enqueue("b", "user", "Second", "", {})
    assert db.claim()["id"] == "a"
    db.start()
    assert db.get("user", "a")["state"] == "failed"
    assert db.claim()["id"] == "b"
    with db.connect() as connection:
        connection.execute("update recipes set updated=0")
    db.expire(1)
    assert [r["id"] for r in db.list("user")] == ["b"]


def test_no_silent_unit_swap():
    r = draft(
        "X",
        parse_notes("00:00 Add 2 tsp flour", 2),
        2,
        actions=[{"ids": [0], "instruction": "Add 2 tbsp flour."}],
    )
    assert r["steps"][0]["instruction"] == "Add 2 tsp flour"
    assert "unit missing" in r["sources"][0]["flags"][0]


def test_all_manual_notes_preserved():
    r = draft(
        "X", parse_notes("00:00 Add carrots\n00:01 It should look shiny", 3), 3, method="notes"
    )
    assert len(r["steps"]) == 2


def test_old_job_cleanup_leaves_unrelated_files(tmp_path):
    unrelated = tmp_path / "clips" / "personal"
    unrelated.mkdir(parents=True)
    Store(tmp_path).start()
    assert unrelated.exists()
