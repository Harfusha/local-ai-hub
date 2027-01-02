"""Synthetic, schema-valid file-card proposals for teacher pipeline tests."""
import json

from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION

CONTRACT = "file-card:" + PREPROCESS_ANALYZER_VERSION


def file_card_response(source, purpose="Describes the source."):
    card = {
        "purpose": purpose, "business_rules": [], "symbols": [], "dependencies": [],
        "side_effects": [], "risks": [], "tests": [], "keywords": [],
        "evidence": [{"field": "purpose", "value": purpose, "quote": source}],
    }
    return {"ideal_output": json.dumps(card), "label": card,
            "evidence": [{"start": 0, "end": len(source), "quote": source}]}


def file_card_prompt_text(prompt):
    source = prompt["messages"][-1]["content"].split("\n\nSOURCE:\n", 1)[1]
    return file_card_response(source)["ideal_output"]
