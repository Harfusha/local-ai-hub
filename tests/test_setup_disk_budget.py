"""Synthetic only: arithmetic, no install/config/volume queries or scans."""
from dataclasses import replace
import unittest

from tools.setup_disk_budget import Allocation, BudgetEstimate, DiskEstimate, VolumeEstimate, evaluate_disk_estimate


class SetupDiskBudgetTests(unittest.TestCase):
    def setUp(self):
        self.estimate = DiskEstimate(
            staged_payload=(Allocation("volume-a", 20),),
            runtime_copy=(Allocation("volume-a", 30),),
            state_migration=(Allocation("volume-b", 40),),
            dependency_expansion=(Allocation("volume-a", 10), Allocation("volume-b", 5)),
        )
        self.free = {"volume-a": 60, "volume-b": 45}

    def evaluate(self, estimate=None, free=None):
        return evaluate_disk_estimate(self.estimate if estimate is None else estimate,
                                      self.free if free is None else free)

    def test_exact_threshold(self):
        self.assertEqual(self.evaluate(), BudgetEstimate("within_estimate", (
            VolumeEstimate("volume-a", 60, 60), VolumeEstimate("volume-b", 45, 45)), ()))

    def test_short_one_byte_on_single_volume(self):
        for free in ({"volume-a": 59, "volume-b": 45}, {"volume-a": 60, "volume-b": 44}):
            with self.subTest(free=free):
                self.assertEqual(self.evaluate(free=free).status, "insufficient")

    def test_other_volume_cannot_cover_shortfall(self):
        self.assertEqual(self.evaluate(free={"volume-a": 59, "volume-b": 10**12}).status, "insufficient")

    def test_allocations_on_same_volume_sum(self):
        joined = replace(self.estimate, state_migration=(Allocation("volume-a", 40),))
        self.assertEqual(self.evaluate(joined, {"volume-a": 99, "volume-b": 5}).status, "insufficient")
        self.assertEqual(self.evaluate(joined, {"volume-a": 100, "volume-b": 5}).status, "within_estimate")

    def test_preserved_runtime_has_explicit_zero_extra_copy(self):
        preserved = replace(self.estimate, runtime_copy=())
        self.assertEqual(self.evaluate(preserved, {"volume-a": 30, "volume-b": 45}).status, "within_estimate")
        self.assertEqual(self.evaluate(preserved, {"volume-a": 29, "volume-b": 45}).status, "insufficient")

    def test_unknown_component_never_qualified(self):
        for component in ("staged_payload", "runtime_copy", "state_migration", "dependency_expansion"):
            with self.subTest(component=component):
                result = self.evaluate(replace(self.estimate, **{component: None}))
                self.assertEqual((result.status, result.unknown_components), ("unknown", (component,)))

    def test_missing_or_unproven_capacity_never_qualified(self):
        for free in ({}, {"volume-a": 60}, {"volume-a": 60, "volume-b": None},
                     {"volume-a": 60, "volume-b": True}, {"volume-a": 60, "volume-b": -1},
                     {"volume-a": 60, "volume-b": 45.0}, {"volume-a": 60, "volume-b": "45"}):
            with self.subTest(free=free):
                self.assertEqual(self.evaluate(free=free).status, "unknown")

    def test_malformed_allocation_never_credited(self):
        for allocation in (Allocation("volume-a", -1), Allocation("volume-a", True),
                           Allocation("volume-a", 3.5), Allocation("", 3),
                           Allocation(None, 3), ("volume-a", 3), Allocation(" ", 3)):
            with self.subTest(allocation=allocation):
                result = self.evaluate(replace(self.estimate, runtime_copy=(allocation,)))
                self.assertEqual((result.status, result.unknown_components), ("unknown", ("runtime_copy",)))

    def test_unrelated_observed_volume_not_used(self):
        self.assertEqual(self.evaluate(free={**self.free, "unrelated": None}), self.evaluate())

    def test_all_explicitly_zero(self):
        self.assertEqual(self.evaluate(DiskEstimate((), (), (), ()), {}), BudgetEstimate("within_estimate", (), ()))

    def test_unknown_and_shortage_is_blocked_unknown_not_qualified(self):
        result = self.evaluate(replace(self.estimate, dependency_expansion=None), {"volume-a": 49, "volume-b": None})
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.volumes, (VolumeEstimate("volume-a", 50, 49), VolumeEstimate("volume-b", 40, None)))

    def test_input_order_not_a_capacity_identity(self):
        reversed_dependency = replace(self.estimate, dependency_expansion=tuple(reversed(self.estimate.dependency_expansion)))
        self.assertEqual(self.evaluate(reversed_dependency), self.evaluate())


if __name__ == "__main__":
    unittest.main()
