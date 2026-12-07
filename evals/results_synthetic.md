# Synthetic Fixture Evaluation (12 meetings, 24 questions)

- **Questions evaluated:** 24
- **Winning format:** `mcf-bm25`

| Format | Accuracy | Meeting Recall | Avg Tokens Read | Token Reduction | Avg Tool Calls | Avg Latency | Speedup |
|---|---:|---:|---:|---:|---:|---:|---:|
| `raw-json` | 24/24 (100.0%) | 100.0% | 2,420 | 1.0x | 6.29 | 1.4 ms | 1.0x |
| `md-cards` | 24/24 (100.0%) | 100.0% | 1,981 | 1.2x | 3.62 | 0.7 ms | 2.0x |
| `mcf-bm25` | 24/24 (100.0%) | 100.0% | 1,102 | 2.2x | 2.62 | 0.5 ms | 3.0x |
| `mcf-hybrid` | 24/24 (100.0%) | 100.0% | 1,326 | 1.8x | 2.96 | 0.7 ms | 2.0x |
