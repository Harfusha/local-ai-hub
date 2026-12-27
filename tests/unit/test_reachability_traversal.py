from local_ai_hub.reachability_analysis import analyze_reachability


def test_file_call_edges_are_expanded_once_for_many_reachable_symbols():
    class CountedCalls(set):
        iterations = 0

        def __iter__(self):
            self.iterations += 1
            return super().__iter__()

    definitions = {
        f"module.py:{index}:{name}": {"name": name, "file": "module.py", "line": index}
        for index in range(500)
        for name in [f"function_{index}"]
    }
    by_name = {item["name"]: [key] for key, item in definitions.items()}
    calls = CountedCalls(by_name)

    ambiguous, reachable, ambiguous_symbols, unreachable = analyze_reachability(
        definitions, by_name, {"module.py": calls}, ["module.py"]
    )

    assert not ambiguous and not ambiguous_symbols and not unreachable
    assert len(reachable) == len(definitions)
    assert calls.iterations <= 2
