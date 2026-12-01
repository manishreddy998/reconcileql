# Benchmark results, holdout set

Demo database seed 7, 6,000 orders. Produced by `python bench/run.py --set holdout`.

| Measure | Value |
|---|---:|
| Cases | 20 |
| Causes to find (labels) | 21 |
| Causes found | 19 (90.5%) |
| Cases with the exact cause set | 18 (90.0%) |
| Wrong causes reported (false positives) | 1 in 1 cases |
| No difference controls with no cause reported | 2 of 2 |
| Cases where the causes add up to the gap | 20 of 20 |
| Crashes | 0 |
| Median time per case | 0.043 s |
| Slowest case | 0.268 s |

## Per cause

| Cause | Cases | Found | Catch rate | False positives |
|---|---:|---:|---:|---:|
| `join_fanout` | 3 | 3 | 100.0% | 0 |
| `join_drop` | 2 | 2 | 100.0% | 0 |
| `filter` | 5 | 3 | 60.0% | 0 |
| `null_handling` | 3 | 3 | 100.0% | 0 |
| `time_window` | 4 | 4 | 100.0% | 0 |
| `duplicates` | 2 | 2 | 100.0% | 0 |
| `grain` | 2 | 2 | 100.0% | 0 |
| `missing_rows` | 0 | 0 | n/a | 1 |

## Every case

| Case | Expected | Reported | Result | Time |
|---|---|---|---|---:|
| h-filter-like | filter | filter | exact | 0.177 s |
| h-filter-or | filter | filter | exact | 0.180 s |
| h-filter-inside-cte | filter | missing_rows | differs | 0.047 s |
| h-filter-case-metric | filter | none | differs | 0.106 s |
| h-fanout-using | join_fanout | join_fanout | exact | 0.164 s |
| h-fanout-on-customer | join_fanout | join_fanout | exact | 0.042 s |
| h-control-join-aggregated-payments | none | none | exact | 0.025 s |
| h-drop-subquery-join | join_drop | join_drop | exact | 0.268 s |
| h-null-not-like | null_handling | null_handling | exact | 0.038 s |
| h-null-is-not-null | filter | filter | exact | 0.164 s |
| h-null-case | null_handling | null_handling | exact | 0.022 s |
| h-time-at-time-zone | time_window | time_window | exact | 0.032 s |
| h-time-extract | time_window | time_window | exact | 0.022 s |
| h-time-on-joined-table | time_window | time_window | exact | 0.029 s |
| h-dup-group-by-dedup | duplicates | duplicates | exact | 0.041 s |
| h-grain-customer-key | grain | grain | exact | 0.079 s |
| h-grain-items-shipping-filtered | grain | grain | exact | 0.044 s |
| h-multi-three | join_drop, join_fanout, time_window | join_drop, join_fanout, time_window | exact | 0.050 s |
| h-multi-dup-null | duplicates, null_handling | duplicates, null_handling | exact | 0.042 s |
| h-control-reordered-filters | none | none | exact | 0.013 s |
