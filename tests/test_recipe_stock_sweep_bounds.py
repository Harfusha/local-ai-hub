import pytest

from local_ai_hub.selected_pack_installer import _stock_recipe_experiment_options, selected_stock_recipe_candidates


@pytest.mark.parametrize("batch,micro,expected", [(512, 512, None), (512, 384, 384), (512, 128, 256)])
def test_batch_sweep_respects_physical_microbatch(batch, micro, expected):
    _, options = _stock_recipe_experiment_options(
        "gemma-cpu-short-4k", {"batch_size": batch, "ubatch_size": micro},
    )
    proposed = [o["parameters"]["batch_size"] for o in options if "batch_size" in o["parameters"]]
    assert proposed == ([] if expected is None else [expected])


def test_catalog_sweeps_preserve_batch_bounds():
    from local_ai_hub.selected_pack_installer import stock

    for role in sorted({manifest.role for manifest in stock.RECIPE_MANIFESTS.values()}):
        for candidate in selected_stock_recipe_candidates(role):
            for option in candidate["experiment_options"]:
                config = {**candidate["recipe"], **option["parameters"]}
                batch, micro = config.get("batch_size"), config.get("ubatch_size")
                if type(batch) is int and type(micro) is int:
                    assert 0 < micro <= batch, (candidate["id"], option["id"])
