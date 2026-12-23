# API coverage inventory

<!-- coverage-task-id: task_audits -->

The full machine-readable API coverage report is generated locally. It is not a
source document and is kept out of version control with other build outputs.

Generate or refresh both reports:

```powershell
python -B tools/surface_inventory.py --write-report --task-id task_audits
```

This writes `build/api-coverage/API_COVERAGE.md` and
`build/api-coverage/API_COVERAGE.json`.

Check source inventory drift and, when present, verify both local reports:

```powershell
python -B tools/surface_inventory.py --check --task-id task_audits
```

The check does not create reports. It succeeds without them when the source
inventory is consistent; if only one local report exists, it reports an
incomplete generated report.
