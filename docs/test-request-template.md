# Test request template

Copy the block below into a message and fill in what you care about. A field left blank, or deleted, takes the
default in `[brackets]`. Before anything runs, Claude replies with a **run card** (see the end) and waits for "go",
unless section A says otherwise. Every option name is one of `musq-testapp --help`'s, or a harness setting.

```
## A. Purpose and control
Question:            <the one thing this test must answer>
Decision it informs: <optional>
Mode:                plan only | dry-run | smoke only | [full run]
Confirm before run:  [yes: show the run card and wait for "go"] | no
Time budget:         <e.g. 1 h>   [estimate in the run card; ask if over 2 h]
Stop and ask if:     [the smoke fails; a harness bug would change results; a host problem; anything this spec does not cover]
Allowed changes:     [none] | harness only | app src/ | prom-dpdk PMD (say what)
Firmware reset:      [gated: only when the SQN guard needs one, no VF, michlpd runs nothing on the NIC] | never
Host restore:        [yes, from the host-state table] | ask first

## B. Cases (DUT, danger51): one line per case
id | design | layout | lcores | options
   design:  rss | musq | swsq | dist (--masters)
   layout:  musq, swsq: G x N (groups x lanes) | rss: N cores | dist: M masters + W workers
   options: any responder option, e.g. --txd 8192 --rx-burst 64 --db-wqes 128 --group-hash src
swsq placement:      [stride (--sw-sq-stride)] | claims
dist:                [--dist-self] (the best distributor, CLAUDE.md) | as listed
Build:               [MUSQ_BUILD=o3, --pkts-per-wqe 1] | o2 | 32 packets per WQE
Common options:      [--rxd 1024 --swap l2l3 --tx-mode accumulate --main-lcore 18]
NF:                  [none] | nat | lb | l3fwd | stats | billing
NF table:            [--dst-pop 1048576 --dst-seed 1] | --nf-pop-file <file>
NF misses:           [pass] | drop with --nf-miss-rate <R>, --skip-holes [on] | off
ESP after steering:  musq, swsq: [stripped by the DUT NIC (--esp-decap nic): ESP is only the steering shim] | kept to the app
Work per packet:     [fixed:0] | fixed:<ns> | bimodal:<lo>/<hi>/<pct> | exp:<mean> | header
Fairness:            [equal cores] | worker cores (distributor rule) | as listed

## C. Traffic (requester, danger50)
The workload is defined once, here. Each design gets its encapsulation by rule, so every case carries the same
packets and only the steering differs:
   rss, dist:   plain packets (UDP, or the trace's own TCP/UDP), no ESP; the NIC steers by RSS, or the dist master
                deals the packets and sends them back in order
   musq, swsq:  the same packets inside ESP with an incrementing SN (the NIC round robin steers by it), encrypted
                by the requester's NIC (--esp-encap hw); one SA per ring: one ring -> one SA (--esp-sa port),
                G groups -> G SAs whose sources --hash-probe places one per group
Exceptions:          <a case that must break the rule, and why>  [none]
Generator lcores:    [8: 2,4,...,16]
Flows:               [one 5-tuple per source] | list: sources, ports | trace | trace + K elephants at share E
Destinations:        [fixed 2.2.2.2] | --dst-pop N --dst-zipf s | the trace's
Ports:               [sport 1025-1040 cycled, dport 12345] | fixed: <sport> -> <dport>
Frame size:          [128 B at the application: the same inner packet for every design; ESP adds its bytes on the wire,
                     and the harness sets the ESP cases' --frame-size to match] | <B> at the application | <B> on the wire | the trace's sizes
Rate split:          [even over lcores] | per source (--rps-per-src) | trace: [proportional] | equal
Run length:          [warm-up 1 s, 7 s]
Expected placement:  <which flow lands on which core / group, e.g. 2:1>; checked by [--hash-probe, per-core RX]

## D. Load schedule
Method:              fixed rates | strict search | step-up | overload ladder | a combination
Fixed rates:         <Mpps, ...>                Runs per rate: [2]
Strict search:       start [last known max]; resolution [0.5 at >=20 Mpps, 0.25 at >=8, 0.1]; ladder step [4 x resolution]; confirm [3 of 3]
Step-up:             from <Mpps> by <Mpps> until [both runs at a rate fail]; cap [the generator's limit]
Overload ladder:     [0.9 1.0 1.05 1.1 1.2 1.35 1.5] x max, [2] runs each
Run order:           [all cases at one rate, then the next rate] | case by case

## E. Verdict
Fail on:             [TX refused, RX lost, GEN (offered < 98 % of target), order]; add any of: stranded | whole-run losses | requester LOST
Window:              [steady 1 s windows: offered >= 98 % of the top, first and last dropped] | whole run
Tolerance:           [0 packets; 2 stray non-test frames at the NIC]
Order:               [gate at 0: a run with any packet out of order fails] | gate at <x> reorders per million | measured, not a gate
Order from:          [runs without any whole-run loss only] | all runs
Isolated failure:    [report it, rerun once] | counts as a fail

## F. Recorded in the tables (the raw logs and CSVs keep everything)
[offered, forwarded, NIC TX steady, refused, RX lost (steady / whole run), stranded, per-core RX and CPU busy,
 cycles per packet, busiest core's share, requester sent / matched / lost, decap and NF counters]
Also:                order (all / elephants / background per million, max back) | RTT percentiles | lane telemetry | SW-SQ counters | <other>

## G. Display
Workbook:            [docs/results/<topic>-<date>.xlsx: Summary, one sheet per view, Runs]; values only, native charts
Charts, one per line: <bar | line | scatter | stacked bar>; x: <metric>; y: <metric>; [series: <case>]; [log y]; [one per N cores]
   e.g.              bar; x: case; y: max lossless Mpps; labels: value and busiest core
                     line; x: offered Mpps; y: forwarded Mpps; series: case
Style:               [unique marker per line; RSS aqua, mu_sq blue, stride orange]
PNG:                 [plot.png = the first chart, plot-detail.png = the rest] | none
Chat summary:        [one table of the headline numbers + 3-5 bullets] | <your format>
Compare against:     <finding numbers or campaigns> | [none]

## H. Write-up
Results directory:   [docs/results/<topic>-<date>/ with README, raw/, harness/]
Finding:             [the next number in docs/musq-investigation.md] | none
Memory:              [update] | no
Commit:              [no] | yes: <message>
```

## The run card (Claude's reply before running)

1. **Cases:** the full DUT and requester command line of each case, exactly as the harness will run them, and the
   `--dry-run` result of each. Each case's traffic is named (plain, or ESP with how many SAs and which sources), with
   its frame size at the application and on the wire.
2. **Schedule:** every rate, the runs per rate, the total runs and the estimated time.
3. **Verdict:** what fails a run, and what is only recorded.
4. **Checks first:** the preflight (hosts, builds, firmware) and the smoke, with its pass conditions.
5. **Outputs:** the files and charts, as in G and H.
6. **Deviations:** any field Claude could not follow as written, and what it proposes instead.

During the run, anything outside the spec stops the run and is asked about. Examples: a harness fix that changes a
number, a new criterion, or an extra case. The write-up lists every deviation that was agreed.

## Example: the 2026-11-10 heavy-flow test, as it would be requested now

```
A. Question: max throughput with 3 heavy flows through NAT. Mode: full run. Confirm: yes. Budget: 1 h.
B. rss2 | rss | 2 cores | 20,22 | --doca-mode none --musq-group 0 --txd 8192 --rx-burst 64 --tx-burst 64
   musq2x2 | musq | 2 x 2 | 20-26 | --doca-mode esp_rr --musq-groups 2 --txd 8192 --devargs mu_sq_comp_n=128 --db-wqes 128
   swsq2x2 | swsq | 2 x 2 | 20-26 | --doca-mode esp_rr --musq-groups 2 --sw-sq 2 --txd 8192 --devargs mu_sq_comp_n=128
   NF: nat; NF table: --nf-pop-file nat-table.dst; Work: header; Fairness: as listed
C. Lcores: 6, 2 per flow. Flows: sources 1.1.1.1-3, sport 1025 -> 12345. Expected placement: 2:1.
   Exceptions: musq2x2 and swsq2x2 carry 3 SAs over 2 groups (the 2:1 split), so group 0's two SAs interleave on
   its lanes: order not measured.
   (By the rule: rss2 gets these flows as plain UDP; musq2x2 and swsq2x2 get them inside ESP, one SA per source.
   The 2026-11-10 run predates the rule: its rss2 took ESP too, stripped by the NIC, then RSS on the inner header.)
D. Fixed rates: 18 20 22, 2 runs; then step-up from 24 by 2 until both runs fail; cap 50.
E. defaults
G. bar; x: case; y: max lossless Mpps; labels: value and busiest core
   line; x: offered Mpps; y: forwarded, lost, busiest core load, busiest core CPU; series: case
```
