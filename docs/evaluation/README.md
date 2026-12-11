# Evaluations and measurements

<!-- umbra-figure: docs-evaluation-readme-facts-bd83ce338a -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-bd83ce338a-1-mobile-fc7eabf2c2.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-bd83ce338a-1-00036ce7d5.svg" width="100%" alt="Evaluations and measurements. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

**Sub-millisecond recorded snapshots, 70/70 project workflow runs, and reclaimed idle-tab memory.** Every headline below links to its method and retained samples. Historical latency and agent-task runs were recorded October 13, 2026; memory runs October 21. Runtime release measurements below are dated October 23. Each result applies to its recorded build and workload.

</details>
<!-- /umbra-figure -->

## Site APIs: December 10, 2026

On a local course site that Umbra had already explored and synced, fresh Claude Code sessions answered a question spanning five pages without loading any of them: 5 Umbra calls instead of 11–12, in about two-thirds of the time. Codex answered from the store in one of two runs, more slowly than browsing, and browsed in the other. Two runs per cell, one fixture. [Method, results and limits](site-apis/README.md).

## Releases, updates and help agents: December 8, 2026

A friend's install-and-update path ran end to end in a sandbox before 0.4.0 shipped, and found one bug the tests had missed (updating through the `~/.local/bin` link), now fixed and tested. umbra-doctor gave the supported fix for the reported Canvas bug in every run, where the Umbra skill alone suggested hand-editing JSON. [Method, results and limits](updates/README.md).

## Runtime release: October 23, 2026

<!-- umbra-figure: docs-evaluation-readme-facts-e903cd9229 -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-e903cd9229-1-mobile-2dc4312532.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-e903cd9229-1-baa787234f.svg" width="100%" alt="Runtime release: October 23, 2026. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

**1.32–1.47× throughput and about 82–84% lower sampled peak memory** in three matched single-worker fixture repeats. The final build also cut observation-response tokens by **51.5–57.9%** with exact reconstruction through all three transports, and passed semantic ownership/fairness/cancellation checks through **32 clients**.

</details>
<!-- /umbra-figure -->

<!-- umbra-figure: docs-evaluation-readme-facts-de526ada8a -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-de526ada8a-1-mobile-010e15f3fc.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-de526ada8a-1-95d8072168.svg" width="100%" alt="Runtime release: October 23, 2026. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

The full concurrency performance grid missed its broad targets; heavy matched 32-worker cells hit the 2 GiB limit. [Final-build checks, every measurement and limits](runtime/RESULTS.md). Historical measurements below remain tied to their recorded builds.

</details>
<!-- /umbra-figure -->

## MiniWoB++: external agent tasks

<!-- umbra-figure: docs-evaluation-readme-facts-64ef5618d0 -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-64ef5618d0-1-mobile-a6c348bc3f.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-64ef5618d0-1-0c7c2e8b27.svg" width="100%" alt="MiniWoB++: external agent tasks. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

All 125 task types, five upstream seed repetitions and both browser arms: **1,250 primary episodes**. Umbra earned full reward on **517/625 (82.7%)**, compared with **489/625 (78.2%)** for Playwright MCP.

</details>
<!-- /umbra-figure -->

<!-- umbra-figure: docs-evaluation-readme-facts-830896f5ea -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-830896f5ea-1-mobile-6208415e00.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-830896f5ea-1-e21a1a9868.svg" width="100%" alt="MiniWoB++: external agent tasks. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

The observed difference is inconclusive: its paired 95% task-bootstrap interval is **−0.64 to +9.60 percentage points**. The action budget also treats native key arrays differently; expanding those keys in a conservative post-hoc calculation gives **494/625 vs 489/625**. These are adapted MCP results, not official leaderboard scores.

</details>
<!-- /umbra-figure -->

- [Full results, failures, sensitivity and per-task table](miniwob/2026-10-13/RESULTS.md)
- [Protocol, benchmark selection and reproduction](protocol.md)
- [Verification and retained raw evidence](miniwob/2026-10-13/VERIFICATION.md)
- [Every episode](miniwob/2026-10-13/results.json), [summary](miniwob/2026-10-13/summary.json), [frozen manifest](miniwob/2026-10-13/manifest.json), [raw evidence hashes](miniwob/2026-10-13/evidence-hashes.json)
<!-- umbra-figure: docs-evaluation-readme-facts-e77228fd68 -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-e77228fd68-1-mobile-e54c7b609b.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-e77228fd68-1-7adf5b0228.svg" width="100%" alt="MiniWoB++: external agent tasks. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- [Supplementary serialized clipboard diagnostic](miniwob/2026-10-13/clipboard-serial/RESULTS.md): 10/10 full reward for each arm; primary results remain unchanged.

</details>
<!-- /umbra-figure -->

## Command latency: the README speed figures

[Full comparison and methodology](latency/README.md) · [measurement receipt](latency/RESULTS.md) · [all samples](latency/results.json)

The showcase ratios use the recorded medians, before rounding:

<!-- umbra-figure: docs-evaluation-readme-table-d0d8b63626 -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-table-d0d8b63626-1-mobile-05e5061236.svg">
  <img src="../../assets/docs/docs-evaluation-readme-table-d0d8b63626-1-ad39392d39.svg" width="100%" alt="Command latency: the README speed figures. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- **Same local fixture:** Accessibility snapshot
- **Umbra daemon socket:** 0.94 ms
- **Playwright Chromium:** 3.57 ms
- **Ratio:** 3.80×

- **Same local fixture:** Click + DOM update
- **Umbra daemon socket:** 1.52 ms
- **Playwright Chromium:** 16.02 ms
- **Ratio:** 10.54×

</details>
<!-- /umbra-figure -->

<!-- umbra-figure: docs-evaluation-readme-facts-aad7a3ecaa -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-aad7a3ecaa-1-mobile-659ea2c2e1.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-aad7a3ecaa-1-359e9f0df2.svg" width="100%" alt="Command latency: the README speed figures. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

Twenty measured runs per cell on one M1 Pro Mac. These project-authored fixtures measure direct daemon socket commands, without MCP framing. Playwright clicks include its actionability checks. They do not establish a general website or end-to-end agent speedup. The full table retains metrics where Chromium is faster: warm local navigation took 6.5 ms with Chromium versus 12.8 ms through Umbra’s daemon socket.

</details>
<!-- /umbra-figure -->

## Memory: the tabs agents leave behind

[Findings, method and limits](memory/README.md) · [every sample](memory/results.json)

<!-- umbra-figure: docs-evaluation-readme-facts-fdd1f381a8 -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-fdd1f381a8-1-mobile-8fc6bd7c97.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-fdd1f381a8-1-42202bf88e.svg" width="100%" alt="Memory: the tabs agents leave behind. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

On a real Mac, the daemon had run 67 hours with 49 tabs agents had opened and never closed: 17.4 GB and 90% of a CPU core. Tabs now rest when unused (hidden after 5 minutes, closed after 15) and the back-forward cache is off. With one agent still working and ten others gone, memory once they had left fell from **2,756 to 331 MB** (8.3×) and their CPU from **15.3 to 1.9 seconds a minute**. When each of six tabs had visited four pages, memory fell from **3,863 to 312 MB** (12.4×). The pages are synthetic and local; command latency was unchanged.

</details>
<!-- /umbra-figure -->

## Project workflow regression

[Agent setups and coverage](regression/README.md) · [full report](regression/RESULTS.md) · [scores](regression/scores.json) · [fixture and graders](proving-ground.md)

<!-- umbra-figure: docs-evaluation-readme-facts-e583a7903f -->
<picture>
  <source media="(max-width: 600px)" srcset="../../assets/docs/docs-evaluation-readme-facts-e583a7903f-1-mobile-fbe1e37224.svg">
  <img src="../../assets/docs/docs-evaluation-readme-facts-e583a7903f-1-5d27fcff37.svg" width="100%" alt="Project workflow regression. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

All 70 runs passed: 14 project-authored tasks in five agent setups. This measures the tested workflows, not general browser reliability. Models and Umbra revisions differed between setups.

</details>
<!-- /umbra-figure -->

## Testing and development

[Local test suites, build commands and SVG generation](../development.md) · [security and limitations](../security.md)
