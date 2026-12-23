from __future__ import annotations


def redundant_symbol_fields(name: object, name_path: object, container: object) -> set[str]:
    """Fields whose lowercase text is already covered by name_path grams."""
    path = str(name_path or "").lower()
    return {
        field for field, value in (("name", name), ("container", container))
        if (text := str(value or "").lower()) and text in path
    }
