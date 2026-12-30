"""Input validation, AI output checks and quality rules."""
import json

import pytest

from app import content, mock_ai, web
from driver import brief


@pytest.mark.parametrize("sample", web.SAMPLES, ids=lambda s: s["title"])
@pytest.mark.parametrize("tone", content.TONES)
@pytest.mark.parametrize("variant", range(4))
@pytest.mark.parametrize("note", ["", "make it shorter"])
def test_mock_ai_output_passes_all_checks(sample, tone, variant, note):
    data, errors = content.parse_brief({**sample, "tone": tone})
    assert not errors
    script = mock_ai.script(data, note, variant, invent=False)
    scenes = mock_ai.scenes({"script": script})
    result = {"title": data.title, **script, **scenes}
    assert [c for c in content.quality_checks(data, result) if not c["passed"]] == []


@pytest.mark.parametrize("changes, message", [
    ({"title": "Hi"}, "title"),
    ({"facts": ["Only one fact is here"]}, "facts"),
    ({"facts": ["The same fact twice"] * 3}, "same fact"),
    ({"facts": ["too short", "x", "y"]}, "10 to 200"),
    ({"audience": "robots"}, "audience"),
    ({"target_seconds": 9999}, "target length"),
    ({"test_mode": "drop tables"}, "test mode"),
    ({"extra": 1}, "extra"),
    ({"title": "Bad \x00 title"}, "control"),
    ({"avoid": ["clock"]}, "banned term"),
    ({"title": "A shocking clock"}, "banned term"),
    ({"facts": [f"Fact {i} " + "word " * 20 for i in range(8)]}, "leave room"),
])
def test_invalid_briefs_get_a_clear_message(changes, message):
    parsed, errors = content.parse_brief(brief(**changes))
    assert parsed is None
    assert message in " ".join(errors)


@pytest.mark.parametrize("data", [None, "text", 5, [], {}, {"title": None}])
def test_other_input_is_refused_without_a_crash(data):
    assert content.parse_brief(data)[0] is None


@pytest.mark.parametrize("text, error", [
    ('Sure! {"paragraphs": [', "not valid JSON"),
    ("", "not valid JSON"),
    ("[" * 40_000, "not valid JSON"),
    ("x" * 50_001, "too long"),
    ('{"paragraphs": []}', "wrong structure"),
    ('{"paragraphs": "text"}', "wrong structure"),
    ("null", "wrong structure"),
])
def test_malformed_ai_output_is_refused(text, error):
    output, message = content.parse_ai_output("script", text)
    assert output is None and error in message


def checks_after(change):
    data, _ = content.parse_brief(brief())
    script = mock_ai.script(data, "", 0, invent=False)
    result = {"title": data.title, **script, **mock_ai.scenes({"script": script})}
    result = json.loads(json.dumps(result))
    change(result)
    return {c["name"] for c in content.quality_checks(data, result) if not c["passed"]}


def add_text(text):
    return lambda c: c["paragraphs"][0].update(text=c["paragraphs"][0]["text"] + text)


@pytest.mark.parametrize("change, failed", [
    (add_text(" It cost 500 coins."), "No invented numbers"),
    (add_text(" A miracle!"), "No banned terms"),
    (add_text(" It was Haunted."), "No banned terms"),
    (add_text(" word" * 200), "Length fits the target"),
    (lambda c: c["paragraphs"][1].update(facts=[]), "Uses every fact"),
    (lambda c: c["paragraphs"][1].update(facts=[1, 7]), "Uses every fact"),
    (lambda c: c["scenes"].pop(), "One scene for each paragraph"),
    (lambda c: c["scenes"][0].update(seconds=50), "Scene times match the narration"),
    (lambda c: c["scenes"][0].update(visual="Sign from 1777"), "No invented numbers"),
])
def test_each_quality_rule_finds_its_problem(change, failed):
    assert failed in checks_after(change)


def test_the_same_brief_gets_the_same_key_despite_spacing_and_case():
    a, _ = content.parse_brief(brief())
    b, _ = content.parse_brief(brief(title="  THE clock  that ran backwards ", facts=[f.upper() for f in brief()["facts"]]))
    c, _ = content.parse_brief(brief(tone="playful"))
    assert content.brief_key(a) == content.brief_key(b) != content.brief_key(c)
