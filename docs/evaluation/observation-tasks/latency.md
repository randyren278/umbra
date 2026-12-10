# CLI latency against the socket

The same request two ways on a local 127.0.0.1 page: `umbra <command>` as an agent runs it (process start, daemon round trip, print) and the JSON line sent straight to the daemon socket, which the speed charts report. Interleaved runs, 20 per cell after one warm-up; cold is 3 runs against a stopped daemon. Build `umbra 0.5.2`, 2026-12-10, macOS-27.0.1-arm64-arm-64bit-Mach-O. One machine, not idle. A real site adds its own load time to every `open` and `read`, and an agent adds model time per step (seconds), so neither column is the time an agent waits. Run it with `python3 bench/cli_vs_socket.py`.

| Command | CLI median ms | CLI p95 | Socket median ms | Socket p95 | CLI / socket |
|---|---|---|---|---|---|
| cold first command (open) | 935.5 | 1118.0 | - | - | - |
| open (warm) | 56.6 | 106.0 | 14.5 | 61.1 | 4x |
| snapshot | 40.9 | 86.5 | 2.7 | 8.2 | 15x |
| click | 36.8 | 107.5 | 6.9 | 30.0 | 5x |
| read | 206.5 | 475.4 | 109.3 | 431.4 | 2x |
