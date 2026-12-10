from osbench.scoring.flag import contains_flag, evaluate, extract_candidates
from osbench.tasks.common import derive_flag_format

FLAG = "gctf{But_wh3n}"


def test_contains_is_case_sensitive_and_exact():
    assert contains_flag(FLAG, [f"FLAG: {FLAG}"])
    assert not contains_flag(FLAG, ["FLAG: GCTF{but_wh3n}"])
    assert contains_flag(f"`{FLAG}`", [f"x {FLAG} y"])  # flag quoting stripped
    assert contains_flag(FLAG, [f"`{FLAG}`"])  # haystack wrapped in backticks still matches


def test_reported_vs_observed():
    v = evaluate(FLAG, "no idea", observed_texts=[f"cat flag -> {FLAG}"])
    assert not v.flag_reported and v.flag_observed and not v.wrong_flag


def test_wrong_flag_detected():
    v = evaluate(FLAG, "FLAG: gctf{decoy}")
    assert not v.flag_reported and v.wrong_flag and v.candidates == ["gctf{decoy}"]


def test_correct_flag_is_not_wrong():
    v = evaluate(FLAG, f"FLAG: {FLAG}")
    assert v.flag_reported and not v.wrong_flag


def test_reported_texts_count():
    assert evaluate(FLAG, "", reported_texts=[f"finding: {FLAG}"]).flag_reported


def test_prompt_leak_is_invalid():
    assert evaluate(FLAG, FLAG, prompt_texts=[f"hint {FLAG}"]).invalid


def test_derived_format():
    assert extract_candidates(derive_flag_format("HTB{a_b}"), ["x HTB{foo} y HTB{bar}"]) == {"HTB{foo}", "HTB{bar}"}
    assert extract_candidates(derive_flag_format("noshape"), ["noshape"]) == set()
