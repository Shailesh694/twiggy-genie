import pytest

from backend.app.agent.service import (
    is_explicit_confirmation,
    parse_tool_arguments,
)


@pytest.mark.parametrize(
    "message",
    [
        "yes",
        "Yes please!",
        "confirm",
        "confirm order",
        "go ahead",
        "place the order",
        "I confirm",
    ],
)
def test_explicit_confirmation_accepts_clear_phrases(message):
    assert is_explicit_confirmation(message) is True


@pytest.mark.parametrize(
    "message",
    [
        "yes but change the address",
        "maybe",
        "not yet",
        "what is the total?",
        "I want to see the menu",
        "yes, but remove the dessert",
    ],
)
def test_explicit_confirmation_rejects_ambiguous_phrases(message):
    assert is_explicit_confirmation(message) is False


def test_parse_tool_arguments_accepts_json_string():
    assert parse_tool_arguments('{"quantity": 2}') == {"quantity": 2}


def test_parse_tool_arguments_accepts_object():
    assert parse_tool_arguments({"quantity": 2}) == {"quantity": 2}


def test_parse_tool_arguments_rejects_invalid_json():
    with pytest.raises(ValueError):
        parse_tool_arguments("{invalid}")


def test_parse_tool_arguments_rejects_non_object():
    with pytest.raises(ValueError):
        parse_tool_arguments('["not", "an", "object"]')
