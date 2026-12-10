"""Stable identity for the model-generated file-card contract."""

FILE_CARD_PROMPT_VERSION = "file-card-v8"
FILE_CARD_OUTPUT_SCHEMA_ID = "preprocess.file-card.v7"
FILE_CARD_SYSTEM = (
    "Build a dense reusable semantic card for this source file. Extract facts only. "
    "State the main behavior in purpose. Replace a generic file-type description from the baseline "
    "with behavior grounded in CURRENT SOURCE. Add one evidence entry for purpose with the purpose as value "
    "and a short, exact quote copied from CURRENT SOURCE as quote. "
    "Keep strings short and useful for later repository search/reasoning. "
    "Preserve correct facts from DETERMINISTIC BASELINE and add only facts supported by CURRENT SOURCE. "
    "Return exactly one JSON object matching the supplied schema. No markdown or prose."
)
