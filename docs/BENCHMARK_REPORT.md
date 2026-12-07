# Market Data V2 Benchmark

Environment: Linux/NixOS, Python 3.12.13, current network, CCXT 4.5.50.
Raw output: `docs/market_data/benchmark.json`.

Command:

```bash
PYTHONPATH=. .venv/bin/python scripts/market_data_v2_benchmark.py
```

## Network (3 runs, ms)

| Operation | Median | Min | Max |
|---|---:|---:|---:|
| 1,500 closed 5m BTCUSDT bars via CCXT (paged) | 502.6 | 310.0 | 978.7 |
| 500 native OI samples | 107.1 | 105.8 | 107.8 |
| 500 funding points | 111.2 | 104.3 | 407.4 |
| 500 long/short samples | 104.4 | 103.3 | 143.8 |

## Local SQLite

| Operation | Result |
|---|---:|
| Read 5,000 stored OI points | 137.9 ms |
| Peak Python memory during read | ~2.5 MiB |

These numbers include internet and exchange latency.  They are descriptive and must
not be treated as SLA; repeat on the target network before cut-over.

## Interpretation

- Native metric endpoints are ~0.1s per call from this host; a continuous 5m scheduler
  must use the shared REST budget and must not poll every symbol aggressively.
- 1,500 bars require pagination and are slower; cache/background sync is required for
  interactive chart switching.
- V2 should never call REST synchronously on the WebSocket event loop; all calls use
  `asyncio.to_thread`/semaphores and the caller schedules them outside the hot path.
