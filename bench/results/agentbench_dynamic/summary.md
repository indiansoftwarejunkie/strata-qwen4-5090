| scenario | wall | agents (total time) | per-agent decode tok/s (median) | later-turn TTFT median | chat TTFT p50 / p95 / max | overall tok/s (wall) | tok/s while decoding | decodes in parallel |
|---|---|---|---|---|---|---|---|---|
| A1 | 110s | A1 110s | A1 554 | A1 0.20s | - | 55 | 548 | 1.00 |
| A1A2 | 206s | A1 202s / A2 206s | A1 185 / A2 126 | A1 1.41s / A2 0.64s | - | 58 | 218 | 1.54 |
| A1A2C | 215s | A1 215s / A2 211s | A1 104 / A2 153 | A1 0.48s / A2 1.41s | 0.28 / 30.19 / 42.62 s | 57 | 183 | 1.59 |
| C | 153s | - | chat 330 | - | 0.05 / 0.06 / 1.03 s | 1 | 405 | 1.00 |

Agent A1 against its own run alone (the same work every time):

| scenario | A1 total time | slowdown | A1 decode tok/s (median) | vs alone | correct (retrieval / count) |
|---|---|---|---|---|---|
| A1 | 110s | x1.00 | 554 | 100% | 16/20 / 20/20 |
| A1A2 | 202s | x1.83 | 185 | 33% | 16/20 / 20/20 |
| A1A2C | 215s | x1.95 | 104 | 19% | 17/20 / 20/20 |
