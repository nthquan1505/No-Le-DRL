# Example Benchmark Run Commands

## Run Automated Package Unit & Integration Tests

### PowerShell
```powershell
& "C:\Users\Dell\anaconda3\python.exe" -m pytest evaluation/benchmark_3x3/tests -v
```

### Standard Shell
```bash
python -m pytest evaluation/benchmark_3x3/tests -v
```

## Full Gated Benchmark Workflow (`2026-11-29_rubricv2_samplecurrent_seed42`)

```powershell
$PY = "C:\Users\Dell\anaconda3\python.exe"
$CFG = "evaluation/benchmark_3x3/config/benchmark_config.yaml"
$RUN = "2026-11-29_rubricv2_samplecurrent_seed42"

# Stage A: Preflight
& $PY -m evaluation.benchmark_3x3.cli preflight --config $CFG

# Stage B: Prepare cohort, event families, grouped split, leakage audit, and queries
& $PY -m evaluation.benchmark_3x3.cli prepare --config $CFG --run-id $RUN

# Stage C: Build isolated Train-only Sample index
& $PY -m evaluation.benchmark_3x3.cli build-index --config $CFG --run-id $RUN

# Stage D: Execute all 9 configurations on Dev
& $PY -m evaluation.benchmark_3x3.cli run-dev --config $CFG --run-id $RUN

# Stage E: Select best configuration strictly from Dev results
& $PY -m evaluation.benchmark_3x3.cli select-config --config $CFG --run-id $RUN --config-id E11

# Stage F: Evaluate ONLY selected configuration on Locked Test
& $PY -m evaluation.benchmark_3x3.cli run-test --config $CFG --run-id $RUN

# Stage G: Verify production hashes and generate final benchmark report
& $PY -m evaluation.benchmark_3x3.cli verify-integrity --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli report --config $CFG --run-id $RUN --unit-tests-passed
```
