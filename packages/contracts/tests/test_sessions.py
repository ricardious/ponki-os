import pytest
from pydantic import ValidationError

from ponki_contracts.sessions import (
    SessionCreateRequest,
    format_login_code,
    normalize_login_code,
)


@pytest.mark.parametrize("typed", ["ABCDE-01234", "abcde 01234", " abcde-oi234 ", "ABCDEOL234"])
def test_codes_tolerate_how_people_type_them(typed):
    assert normalize_login_code(typed) == "ABCDE01234"


def test_code_is_shown_in_two_halves():
    assert format_login_code("ABCDE01234") == "ABCDE-01234"


@pytest.mark.parametrize("bad", ["", "ABCDE0123", "ABCDE012345", "ABCDE0123U", "ABCDE0123é"])
def test_invalid_codes_are_rejected_without_leaking(bad):
    with pytest.raises(ValidationError) as error:
        SessionCreateRequest.model_validate({"code": bad})
    assert not bad or bad not in str(error.value)


def test_code_is_not_in_the_repr():
    assert "ABCDE01234" not in repr(SessionCreateRequest(code="ABCDE-01234"))
