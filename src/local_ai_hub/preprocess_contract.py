"""Stable identity for the model-generated file-card contract."""

FILE_CARD_PROMPT_VERSION = "file-card-v13"
FILE_CARD_OUTPUT_SCHEMA_ID = "preprocess.file-card.v9"
FILE_CARD_SYSTEM = (
    "Build a dense reusable semantic card for this source file. Extract facts only. "
    "State the main behavior in purpose. Replace a generic file-type description from the baseline "
    "with behavior grounded in CURRENT SOURCE. Add one evidence entry for purpose with the purpose as value "
    "and a short, exact quote copied from CURRENT SOURCE as quote. "
    "Optionally include process_flow only for one short, contiguous control-flow slice whose entry, steps, "
    "and transitions are explicit in CURRENT SOURCE and fit one exact quote of at most 500 characters. "
    "Add a process_flow evidence entry whose quote contains that complete slice. Do not invent missing "
    "transitions, business meaning, or runtime behavior; omit process_flow when dispatch or conditions are dynamic, "
    "external, or ambiguous. "
    "Extract explicit business_rules when CURRENT SOURCE states a domain rule, invariant, eligibility condition, "
    "state transition, or exception. Do not infer rules from names or comments alone. For every business_rules "
    "entry add an evidence item with field=business_rules, the same statement as value, and an exact source quote. "
    "Keep each rule narrow and independently understandable; omit unsupported or ambiguous rules. These are drafts, "
    "not verified behavior. This must work for any project domain, not only commerce. "
    "Keep strings short and useful for later repository search/reasoning. "
    "Do not assign confidence or verification status. The host assigns provenance. "
    "Preserve correct facts from DETERMINISTIC BASELINE and add only facts supported by CURRENT SOURCE. "
    "Use empty arrays for unavailable fields. Never put blank strings in arrays. "
    "For prose or configuration files, leave symbols and dependencies empty unless explicitly present. "
    "Leave tests, side_effects and risks empty unless the source explicitly contains them. "
    "Never repeat a word or an array item to fill a field. Prefer one short supported item per field. "
    "Return exactly one JSON object matching the supplied schema. No markdown or prose."
)

# Optional compact model contract; canonical persisted cards remain unchanged.
COMPACT_FILE_CARD_PROMPT_VERSION = "file-card-compact-v3"
COMPACT_FILE_CARD_OUTPUT_SCHEMA_ID = "preprocess.file-card.compact.v1"
COMPACT_FILE_CARD_SYSTEM = (
    "Summarize what CURRENT SOURCE actually does, not its name or signature. "
    "Return a short purpose and the first/last numbered source lines supporting it. "
    "Use the shortest contiguous inclusive span of supplied complete numbered lines for every claim; "
    "its exact nonblank quote must be at most 500 raw characters, including whitespace and newlines, excluding line numbers. "
    "Never cite omitted, partial or nonexistent lines. "
    "List only explicit business rules or invariants with their separate supporting line ranges. "
    "Optionally describe one short contiguous process flow only if every step and transition is explicit. "
    "Omit uncertain claims and dynamic behavior; do not copy source code or invent facts. "
    "Return only the JSON object. The host resolves evidence and preserves parser facts. "
    "Each purpose and rule describes exact behavior with concrete conditions, constants, outcomes and state changes. "
    "Each rule describes a complete branch in its full context: keep AND/OR together; include preceding guards for any success claim, and never split necessary conditions into individually sufficient ones. "
    "Include explicitly stated exceptions and configuration values. Do not copy code or invent details. "
    "Example (illustrative only): SOURCE 1: def alert(temp, muted): 2:     return temp >= 40 and not muted. A supported rule is: Returns true only if temperature is at least 40 and alerts are not muted; start_line 2, end_line 2. Never mention the example in the actual answer."
)


def compact_file_card_schema(flow_schema: dict[str, object]) -> dict[str, object]:
    span = {"start_line": {"type": "integer", "minimum": 1}, "end_line": {"type": "integer", "minimum": 1}}
    claim = {"type": "object", "additionalProperties": False,
             "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 500}, **span},
             "required": ["text", "start_line", "end_line"]}
    flow = {"type": "object", "additionalProperties": False,
            "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 500}, **span,
                           "flow": flow_schema},
            "required": ["text", "start_line", "end_line", "flow"]}
    return {"type": "object", "additionalProperties": False,
            "properties": {"purpose": claim, "business_rules": {"type": "array", "maxItems": 12, "items": claim},
                           "process_flow": flow},
            "required": ["purpose", "business_rules"]}
