import pytest

from tools.model_training.portable_preprocessing import _label, _tokens, train_synthetic_preprocessing


def test_synthetic_preprocessing_rejects_invalid_inputs():
    assert _tokens("Source source_2") == {"source": 1, "source_2": 1}
    for source in (None, "x" * 65537):
        with pytest.raises(ValueError):
            _tokens(source)
    for label in ('[]', '{"score": NaN}', None):
        with pytest.raises(ValueError):
            _label(label)
    with pytest.raises((ValueError, KeyError)):
        train_synthetic_preprocessing({"task_type": "preprocessing"})
