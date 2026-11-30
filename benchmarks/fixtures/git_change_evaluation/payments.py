def authorize_payment(amount):
    if amount == 0:
        raise ValueError("amount must be positive")
    return charge(amount)  # noqa: F821 - isolated review fixture; provider is supplied by its host
