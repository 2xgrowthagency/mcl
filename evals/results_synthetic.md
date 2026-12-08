# MCL Synthetic Benchmark (12 meetings: 4x30m, 4x60m, 4x90m; 24 questions)

- **Questions evaluated:** 24
- **Winning format:** `mcl-bm25`

## Overall

| Format | Accuracy | Meeting Recall | Avg Tokens Read | Token Reduction | Avg Tool Calls | Avg Latency | Speedup |
|---|---:|---:|---:|---:|---:|---:|---:|
| `raw-json` | 24/24 (100.0%) | 100.0% | 7,967 | 1.0x | 6.83 | 2.9 ms | 1.0x |
| `md-cards` | 24/24 (100.0%) | 100.0% | 3,711 | 2.1x | 3.79 | 1.1 ms | 2.7x |
| `mcl-bm25` | 24/24 (100.0%) | 100.0% | 1,177 | 6.8x | 2.71 | 1.6 ms | 1.8x |
| `mcl-hybrid` | 24/24 (100.0%) | 100.0% | 1,371 | 5.8x | 3.00 | 1.2 ms | 2.3x |

## By Meeting Length Condition

| Length | Format | Accuracy | Avg Tokens Read | Token Reduction | Avg Tool Calls | Avg Latency | Speedup |
|---|---|---:|---:|---:|---:|---:|---:|
| 30 min | `raw-json` | 8/8 (100.0%) | 7,526 | 1.0x | 6.62 | 3.6 ms | 1.0x |
| 30 min | `md-cards` | 8/8 (100.0%) | 3,375 | 2.2x | 3.62 | 1.2 ms | 3.1x |
| 30 min | `mcl-bm25` | 8/8 (100.0%) | 1,079 | 7.0x | 2.62 | 0.8 ms | 4.8x |
| 30 min | `mcl-hybrid` | 8/8 (100.0%) | 1,330 | 5.7x | 3.00 | 1.0 ms | 3.8x |
| 60 min | `raw-json` | 8/8 (100.0%) | 7,332 | 1.0x | 7.00 | 2.9 ms | 1.0x |
| 60 min | `md-cards` | 8/8 (100.0%) | 4,163 | 1.8x | 4.00 | 1.0 ms | 3.0x |
| 60 min | `mcl-bm25` | 8/8 (100.0%) | 1,291 | 5.7x | 2.75 | 2.6 ms | 1.1x |
| 60 min | `mcl-hybrid` | 8/8 (100.0%) | 1,359 | 5.4x | 2.88 | 1.9 ms | 1.6x |
| 90 min | `raw-json` | 8/8 (100.0%) | 9,044 | 1.0x | 6.88 | 2.1 ms | 1.0x |
| 90 min | `md-cards` | 8/8 (100.0%) | 3,595 | 2.5x | 3.75 | 1.0 ms | 2.0x |
| 90 min | `mcl-bm25` | 8/8 (100.0%) | 1,162 | 7.8x | 2.75 | 1.6 ms | 1.3x |
| 90 min | `mcl-hybrid` | 8/8 (100.0%) | 1,423 | 6.4x | 3.12 | 0.9 ms | 2.4x |
