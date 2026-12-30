import pytest

from local_ai_hub.model_lifecycle import load_model, release_model


def test_owned_process_cannot_be_replaced_before_release():
    class Owner:
        pass

    class Process:
        owned_process = True

        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    owner = Owner()
    process = Process()
    calls = []

    def factory():
        calls.append(True)
        return Process()

    try:
        assert load_model(owner, uses_cuda=True, factory=lambda: process) is process
        with pytest.raises(RuntimeError, match="must be released"):
            load_model(owner, uses_cuda=True, factory=factory)
        assert not calls
        assert not process.closed
    finally:
        release_model(owner, used_cuda=True)
    assert process.closed


def test_owned_process_retains_owner_until_confirmed_release():
    import gc
    import weakref

    class Owner:
        pass

    class Process:
        owned_process = True

        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    owner = Owner()
    reference = weakref.ref(owner)
    process = Process()
    load_model(owner, uses_cuda=True, factory=lambda: process)
    del owner
    gc.collect()
    assert reference() is not None
    assert release_model(reference(), used_cuda=True)
    assert process.closed
    gc.collect()
    assert reference() is None


def test_nonprocess_cuda_owner_is_not_retained():
    import gc
    import weakref

    class Owner:
        pass

    owner = Owner()
    reference = weakref.ref(owner)
    load_model(owner, uses_cuda=True, factory=object)
    del owner
    gc.collect()
    assert reference() is None
