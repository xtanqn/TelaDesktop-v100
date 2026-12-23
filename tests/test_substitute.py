import pytest

from app.substitute import DEFAULT_NAME_TEMPLATE, safe_output_name, substitute


def test_default_template_renders_mode_and_seed() -> None:
    assert substitute(DEFAULT_NAME_TEMPLATE, {"mode": "i2v", "seed": 42, "time": "20261222-120000"}) == "i2v_42_20261222-120000"


def test_unknown_placeholder_is_left_untouched() -> None:
    # Silently blanking an unknown key produces "t2v_.mp4" files nobody asked for.
    assert substitute("{mode}_{lora}", {"mode": "t2v"}) == "t2v_{lora}"


def test_repeated_placeholder_is_replaced_everywhere() -> None:
    assert substitute("{seed}-{seed}", {"seed": 7}) == "7-7"


def test_values_are_stringified() -> None:
    assert substitute("{seed}", {"seed": -1}) == "-1"
    assert substitute("{steps}", {"steps": 25}) == "25"


def test_empty_template_falls_back_to_default() -> None:
    assert substitute("", {"mode": "i2v", "seed": 1, "time": "20261222-120000"}, default=DEFAULT_NAME_TEMPLATE) == "i2v_1_20261222-120000"


def test_non_scalar_values_are_left_as_tokens() -> None:
    assert substitute("{loras}", {"loras": ["a"]}) == "{loras}"


@pytest.mark.parametrize("bad", ["../x", "a/b", "a\\b", "con", "x:y", "..", ""])
def test_unsafe_names_are_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        safe_output_name(bad)


def test_safe_output_name_appends_suffix() -> None:
    assert safe_output_name("shot_42") == "shot_42.mp4"
    assert safe_output_name("shot_42.png") == "shot_42.png"
    assert safe_output_name("still", ".png") == "still.png"


def test_blank_token_does_not_leave_a_dangling_separator() -> None:
    # {size} renders empty for most specs; "i2v_42_" would be an ugly file name.
    assert safe_output_name("i2v_42_") == "i2v_42.mp4"
    assert safe_output_name("i2v__42") == "i2v_42.mp4"
    assert safe_output_name("_lead") == "lead.mp4"
    assert safe_output_name("trail_") == "trail.mp4"


def test_underscore_inside_a_token_value_survives() -> None:
    assert safe_output_name("ref2va_swap_7") == "ref2va_swap_7.mp4"
