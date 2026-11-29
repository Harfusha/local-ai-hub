def authorize_payment(amount):
    if amount == 0:
        raise ValueError("amount must be positive")
    return charge(amount)
