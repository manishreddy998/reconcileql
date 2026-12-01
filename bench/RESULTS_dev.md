# Benchmark results, dev set

Demo database seed 7, 6,000 orders. Produced by `python bench/run.py`.

| Measure | Value |
|---|---:|
| Cases | 56 |
| Causes to find (labels) | 57 |
| Causes found | 57 (100.0%) |
| Cases with the exact cause set | 56 (100.0%) |
| Wrong causes reported (false positives) | 0 in 0 cases |
| No difference controls with no cause reported | 8 of 8 |
| Cases where the causes add up to the gap | 56 of 56 |
| Crashes | 0 |
| Median time per case | 0.034 s |
| Slowest case | 0.293 s |

## Per cause

| Cause | Cases | Found | Catch rate | False positives |
|---|---:|---:|---:|---:|
| `join_fanout` | 10 | 10 | 100.0% | 0 |
| `join_drop` | 6 | 6 | 100.0% | 0 |
| `filter` | 9 | 9 | 100.0% | 0 |
| `null_handling` | 9 | 9 | 100.0% | 0 |
| `time_window` | 8 | 8 | 100.0% | 0 |
| `duplicates` | 7 | 7 | 100.0% | 0 |
| `grain` | 6 | 6 | 100.0% | 0 |
| `expression` | 2 | 2 | 100.0% | 0 |

## Every case

| Case | Expected | Reported | Result | Time |
|---|---|---|---|---:|
| filter-channel | filter | filter | exact | 0.114 s |
| filter-status-list | filter | filter | exact | 0.043 s |
| filter-min-amount | filter | filter | exact | 0.053 s |
| filter-country-on-join | filter | filter | exact | 0.122 s |
| filter-gift-cards-on-lines | filter | filter | exact | 0.129 s |
| filter-channel-list | filter | filter | exact | 0.091 s |
| fanout-payments | join_fanout | join_fanout | exact | 0.052 s |
| fanout-count-payments | join_fanout | join_fanout | exact | 0.055 s |
| fanout-shipping-lines | join_fanout | join_fanout | exact | 0.180 s |
| fanout-left-join-reversed | join_fanout | join_fanout | exact | 0.051 s |
| fanout-discount-lines | join_fanout | join_fanout | exact | 0.144 s |
| fanout-march | join_fanout | join_fanout | exact | 0.038 s |
| drop-customers | join_drop | join_drop | exact | 0.026 s |
| drop-count-customers | join_drop | join_drop | exact | 0.030 s |
| drop-left-vs-inner | join_drop | join_drop | exact | 0.028 s |
| drop-march-customers | join_drop | join_drop | exact | 0.018 s |
| null-distinct-from | null_handling | null_handling | exact | 0.029 s |
| null-coalesce-filter | null_handling | null_handling | exact | 0.029 s |
| null-net-amount | null_handling | null_handling | exact | 0.023 s |
| null-count-column | null_handling | null_handling | exact | 0.025 s |
| null-not-in | null_handling | null_handling | exact | 0.031 s |
| null-count-refunded | null_handling | null_handling | exact | 0.035 s |
| time-between-end | time_window | time_window | exact | 0.024 s |
| time-toronto | time_window | time_window | exact | 0.031 s |
| time-cast-date | time_window | time_window | exact | 0.025 s |
| time-start-off-by-one | time_window | time_window | exact | 0.022 s |
| time-los-angeles-count | time_window | time_window | exact | 0.035 s |
| time-fixed-offset | time_window | time_window | exact | 0.022 s |
| dup-distinct-subquery | duplicates | duplicates | exact | 0.037 s |
| dup-count-distinct | duplicates | duplicates | exact | 0.033 s |
| dup-qualify | duplicates | duplicates | exact | 0.035 s |
| dup-clean-vs-raw | duplicates | duplicates | exact | 0.029 s |
| dup-march-raw | duplicates | duplicates | exact | 0.022 s |
| grain-shipping | grain | grain | exact | 0.109 s |
| grain-count-lines | grain | grain | exact | 0.193 s |
| grain-orders-vs-lines | grain | grain | exact | 0.181 s |
| grain-march-shipping | grain | grain | exact | 0.059 s |
| grain-payments | grain | grain | exact | 0.030 s |
| expression-net | expression | expression | exact | 0.023 s |
| expression-shipping | expression | expression | exact | 0.025 s |
| multi-demo | join_fanout, null_handling, time_window | join_fanout, null_handling, time_window | exact | 0.052 s |
| multi-drop-fanout | join_drop, join_fanout | join_drop, join_fanout | exact | 0.061 s |
| multi-filter-null | filter, null_handling | filter, null_handling | exact | 0.056 s |
| multi-dup-filter | duplicates, filter | duplicates, filter | exact | 0.096 s |
| multi-grain-time | grain, time_window | grain, time_window | exact | 0.091 s |
| multi-null-fanout | join_fanout, null_handling | join_fanout, null_handling | exact | 0.060 s |
| multi-drop-filter | filter, join_drop | filter, join_drop | exact | 0.293 s |
| multi-dup-fanout | duplicates, join_fanout | duplicates, join_fanout | exact | 0.063 s |
| control-flipped-comparison | none | none | exact | 0.022 s |
| control-in-vs-or | none | none | exact | 0.021 s |
| control-cte | none | none | exact | 0.020 s |
| control-coalesce-in-sum | none | none | exact | 0.021 s |
| control-left-join-one-to-one | none | none | exact | 0.021 s |
| control-payments-total | none | none | exact | 0.025 s |
| control-filter-removes-nothing | none | none | exact | 0.021 s |
| control-count-distinct-unique | none | none | exact | 0.018 s |
