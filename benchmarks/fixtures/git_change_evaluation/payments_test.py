import pytest

from src.payments import authorize_payment


def test_negative_amount_is_rejected():
    with pytest.raises(ValueError):
        authorize_payment(-1)
