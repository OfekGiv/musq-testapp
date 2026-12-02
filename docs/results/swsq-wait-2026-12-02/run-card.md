# Test request and run card: sw-sq stride with a waiting doorbell lock against today's try-lock (2026-12-02)

Shown to the user before any host is touched; the run starts on their "go". The request: "I want to test two new
versions of sw solutions. One is similar to swsq stride, but this one waits on the doorbell lock. It continues posting
new WQEs only after submitting the previous with their doorbell. [...] Lets start with the first version". Agreed
before the plan: a queue waits for the lock, rings every written slot up to the first one a neighbour has not
written yet, unlocks and goes on; measured as finding 74's lanes scaling, today's stride measured again the same day.

## The request in the template (A-H)

**A. Purpose and control**
- Question: what does a doorbell lock that every queue waits on change against today's try-lock, on one sw-sq stride
  ring of 2, 4 and 8 lanes: maximum lossless rate in order, CPU a core, latency, and how long the lock is waited for
  and held?
- Decision it informs: which software design is compared with mu_sq; the second new design (a doorbell core) comes
  after this one.
- Mode: full run. Confirm before run: yes. Time budget: about 1 h 45 (smoke 4 min, 356 runs at 15.5 s = 92 min,
  two or three firmware resets of 30 s); no run starts later than 2 h 15 after the go.
- Stop and ask if: the smoke fails on a condition of this card; a run is out of order; a DUT log names another lock
  than its case's or other mbuf pools than finding 74's (the harness stops by itself); a harness bug would change
  results; a host problem; anything outside this card.
- Allowed changes: harness only. The PMD work is done and is not touched during the run; nothing in `src/`, so
  danger50 needs no sync.
- Firmware reset: gated (only when the SQN guard needs one, no VF, michlpd runs nothing on the NIC). **It will be
  needed:** the SQ numbers stand at 0x50c7 of 0x8000 since the boot of 13:45 and a start takes 0x80, so the guard
  asks for a reset after about 90 starts and once more later.
- Host restore: yes if the preflight finds something missing. At 20:44 it found nothing (restored at 16:34, no
  reboot since).

**B. Cases** (DUT danger51, the plain `responder_loop`, main lcore 18, 1 packet a WQE, `--rxd 1024`, RX and TX
burst 32, the PMD reads the SN and places by it, its overload guard on)

| id | design | layout | lcores | build | the lock, as the PMD logs it at start |
|---|---|---|---|---|---|
| swsq1x2 / 1x4 / 1x8 | sw-sq stride, today's lock | 1 x 2 / 4 / 8 | 20,22 / 20-26 / 14,16,20-30 (even) | `MUSQ_BUILD=o3sn` | `ttas + re-check (MLX5_SW_SQ_LOCK 0)` |
| swsqw1x2 / 1x4 / 1x8 | sw-sq stride, waiting lock | the same | the same | `MUSQ_BUILD=o3snlk2` | `ticket (waiting) (MLX5_SW_SQ_LOCK 2)` |

- The two designs run the same command line and the same app binary source; only the PMD library differs, and in it
  only the doorbell and completion lock of the shared SQ.
- Today's lock: after its bitmap word a queue tries the lock; if another queue holds it, it leaves its slots to
  that queue and goes back to RX; the holder re-checks the bitmap after its unlock.
- Waiting lock: a queue takes a ticket (one atomic add), waits for its turn, walks the done run at the head, rings,
  unlocks (a plain store) and only then returns to the application. No re-check. The completion pass only tries the
  lock, as today.
- Ring depth 4096 slots a lane (`--txd 8192 / 16384 / 32768`); one mbuf pool a group: 32,767 / 65,535 / 131,071
  (finding 75's lesson; the harness stops on any other).
- Work: `w0` = `--work header` with 0 us; `nat` = `--nf nat` with the 8-destination table of findings 38-75;
  `w1` = 1 us a packet (the requester's `--service-time fixed:1000`). Accumulate mode; blocks I and H also
  `--tx-mode immediate`.
- Fairness: equal cores, lane for lane.

**C. Traffic** (requester danger50, 8 lcores 2-16, one flow of 16 connections `--sport 1025-1040`, 128 B at the
application inside ESP by the requester's NIC, one SA, 162 B on the wire, `--rx-steer rss`, warm-up 1 s + 7 s). The
NIC deals the SA's packets to the ring's lanes in turn: every lane gets 1/N.

**D. Load schedule** (finding 74's, for six cases)
- **M, strict maxima:** 6 cases x no work, NAT (12 searches). Resolution 0.5 at >= 40 Mpps, 0.25 at >= 20, 0.1
  below; ladder 4 x; confirm 3 of 3. At each maximum two counter runs (`perf stat` over the whole run) and one
  `perf record` run (not judged). Searches start from finding 74's sw-sq maxima for both locks: 33.5 / 43.5 / 41
  without work, 22.75 / 43.5 / 41 through NAT.
- **W, strict maxima with 1 us of work:** 6 searches from 1.84 / 3.65 / 7.3 Mpps, resolution 0.02 / 0.05 / 0.1.
- **L, the load ladder:** every case at 3, 6, 12 and 24 Mpps in all, no work, two runs a point; all cases at one
  rate, then the next.
- **I, the ladder in immediate mode:** the same with `--tx-mode immediate` (a send pass per RX burst: the most
  lock attempts a packet).
- **H, the lock's histograms:** the ladder once more, accumulate and immediate, one run a point, on the builds
  that time the lock (`o3snlk0s`, `o3snlk2s`: cycles the lock is held by a walk and by a completion pass, cycles
  waited for it, cycles from a slot's publish to its doorbell; powers of two). Not used for maxima or CPU (two
  `rdtsc` a pass).

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2, the PMD's
count), GEN (offered < 98 %); a run with any response out of order fails (ORDER). Isolated failure in L, I: rerun
once. Block H's runs are judged the same way; a failed one keeps its histograms, marked as not passed.

**F. Recorded:** the defaults, and
- the lock: `db_busy` (today's lock: attempts that found it held and left; waiting lock: walks that had to wait),
  doorbell rings, re-check rings, completion passes that found the lock busy, claims refused, packets a send pass;
  the four histograms of block H per queue;
- CPU: each core's busy share, cycles a packet, Mpps a core; locked loads, HITM loads and ownership requests
  answered "modified in another core", a packet and a send pass; the profile at each maximum;
- latency: the requester's RTT (min, mean, p50, p90, p99, p99.9, p99.99, max);
- order: the requester's per-connection check and the PMD's counters (empty slots, late, foreign, rebases).

**G. Display:** workbook `docs/results/swsq-wait-2026-12-02.xlsx` (Summary, Maxima, Ladder, Lock, Latency, Runs;
values only, native charts, a unique marker per line; today's lock orange, the waiting lock dark red, mu_sq blue as
a quoted reference):
- bar; x: lanes, one group per work; y: max lossless Mpps; series: today's lock, waiting lock, mu_sq (findings 74/75)
- line; x: lanes; y: cycles a packet a core at 12 and 24 Mpps; series: lock x mode
- line; x: offered Mpps; y: CPU busy a core; series: case; one chart per mode
- line; x: offered Mpps; y: RTT p50 and p99; series: case; one chart per mode
- line; x: offered Mpps; y: share of send passes that met a held lock; series: case
- bar; x: case x rate; y: cycles waited for the lock and cycles it is held (p50, p99); log y
Chat summary: one table and 3-5 bullets. Compared against findings 74 and 75 (mu_sq and RSS are quoted from them,
not run again) and finding 45 (the lock under stress).

**H. Write-up:** `docs/results/swsq-wait-2026-12-02/` (README, raw/, harness/), finding 76, memory. No commit.

## Run card

1. **Cases.** 30 command-line pairs in `dry.txt` (`harness/wait.py dry`, 20:42): 60 of 60 `--dry-run` rc 0. The DUT
   lines (NAT puts `--nf nat --nf-pop-file docs/results/heavy1-nat-2026-11-13/nat-table.dst` before
   `--work header`; blocks I and H add `--tx-mode immediate` at the end; block H runs `MUSQ_BUILD=o3snlk0s` /
   `o3snlk2s`):

   ```
   swsq1x2   MUSQ_BUILD=o3sn    scripts/run.sh --stats-interval 1 --stats-csv <csv> --main-lcore 18 --lcores 20,22 --doca-mode esp_rr --musq-groups 1 --pkts-per-wqe 1 --rxd 1024 --txd 8192 --devargs mu_sq_comp_n=128 --esp-decap nic --sw-sq 2 --sw-sq-stride --rx-burst 32 --tx-burst 32 --sn-recovery pmd --sn-source pmd --work header
   swsqw1x2  MUSQ_BUILD=o3snlk2 scripts/run.sh  ... the same line ...
   1x4       ... --lcores 20,22,24,26 ... --txd 16384 ... --sw-sq 4 ...
   1x8       ... --lcores 14,16,20,22,24,26,28,30 ... --txd 32768 ... --sw-sq 8 ...
   ```

   Resolved by `--dry-run`: binary `build-ppw1-<build>/musq-testapp`, devargs
   `sw_sq_log_grp_size=1|2|3,sw_sq_stride=1,mu_sq_sn=1,mu_sq_sn_mac=1,mu_sq_comp_n=128`. The requester line
   (`--rps` = the rate / 8; block W adds `--service-time fixed:1000`):

   ```
   scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 --traffic esp --esp-encap hw --src-ips 1.1.1.1 --frame-size 162 --dst-ip 2.2.2.2 --sport 1025-1040 --dport 12345 --rx-steer rss --devargs mprq_en=1,rxqs_min_mprq=1 --rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps <R>
   ```

2. **Schedule** (`harness/wait.py plan`): smoke 14 runs; M 12 searches, about 132 runs, 34 min; W 6 searches, about
   66 runs, 17 min; L 48 runs, 12 min; I 48 runs, 12 min; H 48 runs, 12 min; in all about 356 runs, 92 min.
   Command: `wait.py smoke --fw-reset`, then `wait.py run --blocks M,W,L,I,H --fw-reset --until <go + 2 h 15>`.
3. **Verdict.** As E.
4. **Checks first.**
   - Done without the NIC:
     - the PMD port is line for line the model-tested change of 2026-11-21 (`lock-variants.patch`; the added and
       removed lines of the five files equal the patch's);
     - the control build (`o3sn`, rebuilt from the changed tree): its TX and RX burst routines, completion pass and
       skip are the same object code as the library finding 74 ran (compared function by function; only setup
       functions differ, by the offsets behind four new config fields and the new start line);
     - the protocol model with the waiting lock: 8 lanes stride and claims on 2048 slots, 16 lanes on 4096, 2 lanes
       on 512 (23,000-27,000 refused claims), 4000 stops each: nothing stranded, PASS; its control (today's lock
       without the re-check) fails with 223 stranded stops, today's lock passes;
     - `test/model/run.sh`: passes, ThreadSanitizer parts included.
   - Preflight (20:44, read only): nobody on either host, no `musq-testapp`, no VF, nothing of michlpd; firmware
     healthy; host state in place on both hosts; the four app binaries newer than `src/`, the four PMD libraries
     newer than the PMD's sources; danger50 in sync. Repeated right before the smoke.
   - Smoke, 14 runs, stops at the first failure: the six cases without work at 2 Mpps a lane; the waiting lock at
     4 lanes through NAT and at 8 lanes with 1 us of work (0.5 Mpps a lane; the DUT must report 2395 cycles of work
     within 3 %); immediate mode at 2 Mpps a lane: waiting lock 1x2 and 1x8, today's lock 1x8; the histogram builds:
     both locks at 1x2, the waiting lock 1x8 in immediate mode. Pass conditions, finding 74's: lossless and in
     order; all N cores receive, shares within 1 %; the requester matches its requests and prints its RTT table;
     `perf stat` counts all the time; NF without misses; no elastic loop; the PMD reads the SN and places by it,
     counts no late, foreign or rebased packet and under 5000 empty slots; the shared-SQ counters are there. Added:
     the start line names the case's lock; one pool of the expected size; the histogram runs log all four
     histograms of every queue.
5. **Outputs.** As G and H; `runs.csv`, `points.csv`, `hist.csv`, `raw/`, `wait.log`.
6. **Deviations from the template and from the plan, and what to expect.**
   - a. Builds `o3sn` / `o3snlk2` from the private PMD copy (recovery in the PMD, the decisions of 2026-12-01), not
     the template's `o3`.
   - b. Search resolution and works as finding 74 (0.5 from 40 Mpps, 0.25 from 20; NAT and 1 us), not the
     template's defaults.
   - c. mu_sq and RSS are not run; their rows are quoted from findings 74 and 75 (same day, same host state).
   - d. **My addition: block H and the build `o3snlk0s`.** The plan had the histograms for the waiting lock only;
     with today's lock timed too the hold times can be compared. 48 runs, 12 min; `--blocks M,W,L,I` leaves it out.
   - e. Today's lock is measured again although finding 74 has it: the control must repeat 33.5 / 43.5 / 41,
     22.75 / 43.5 / 41 and 1.84 / 3.65 / 7.3 within a search step; if it does not, I stop and ask.
   - f. **At 4 and 8 lanes the ring's TX rate limits without work and through NAT** (43.5 and 41 Mpps, cores 59-99 %
     busy with today's lock). A slower lock shows there as CPU a core, in the ladder and with 1 us of work, and in
     the maximum only once it uses up the cores' spare.
   - g. A queue that waits does not poll its RX queue (`--rxd 1024`), so RX loss is how a long wait fails a run.
     That is the design under test, not a harness matter.
   - h. The completion pass only tries the ticket lock, which is free only when nobody holds or waits. With queues
     queuing all the time (8 lanes, immediate mode) completions could run only once claims are refused; the runs
     report it (`comp_busy_frac`, `sw_refused`). If the smoke fails on it I stop and report: changing that rule
     makes a new variant.
   - i. The `perf record` run at each maximum is not judged (finding 66).
   - j. Gated firmware resets are expected (A), two or three.

## Agreed and done during the run

- **The go.** The user, 20:48: "go" (blocks M, W, L, I, H with gated firmware resets, as the card).
- **Smoke, first pass (20:49-20:52): 10 of 14 passed, stopped at the 11th.** Both locks at 2, 4 and 8 lanes without
  work, the waiting lock through NAT (1x4) and with 1 us of work (1x8), and immediate mode on the waiting lock 1x2
  and on today's lock 1x8: lossless, in order, the PMD named the case's lock, the pools as expected. In accumulate
  mode the two locks were alike (1x8 at 16 Mpps: 45 % busy a core, RTT p50 22 / p99 24 us on both).
- **The stop: `swsqw1x8` in immediate mode at 16 Mpps (2 Mpps a lane) failed on TX refused and late drops**
  (forwarded 15.91 of 16.01 Mpps; today's lock passed the same point at 93 % busy). It is deviation h of the card:
  99.6 % of the completion passes found the ticket lock busy (one completion pass per 256 send passes; today's lock
  at this point: one per 9), 17,652 claims were refused because the ring was full of slots nobody had completed,
  and the PMD counted 2,625 late packets and 83,400 empty slots. All eight cores were 100 % busy (waiting for the
  lock is busy time) with 7.9 packets a send pass against 1.9 with today's lock. Nothing was out of order. Not
  run: the three histogram smoke runs. Asked the user how to go on.
- **The user's decision (20:55): "Holder completes".** Offered: the queue that holds the lock for its doorbell also
  makes the completion pass; the completion pass waits for the lock too; measure as written. Done before the smoke
  was repeated:
  - PMD (private copy, `MLX5_SW_SQ_LOCK 2` only, `MLX5_SW_SQ_COMP_OWED` default 1): the completion pass still only
    tries the lock at the start of a burst; one that found it taken is made by the same queue under its next
    doorbell turn, after the walk and before the unlock (`mlx5_tx_sw_complete_locked`). The lock's name in the start
    line is now `ticket (waiting), the holder completes`, which the harness requires, and each queue logs at port
    stop how many passes it made under a doorbell turn (`comp_held_stop` in `runs.csv`).
  - Protocol model with the rule: nothing stranded at 2, 8 and 16 lanes (4000 stops each). On a tight ring (8 lanes,
    256 slots) the rule as written made 34,504 completion passes and refused 3.9 million claims; with the holder
    completing 750,794 passes and 20,912 refused.
  - All four libraries rebuilt (20:57-20:59). The control's TX and RX burst routines, completion pass and skip are
    still the same object code as the library finding 74 ran.
  - The first smoke's runs are kept as `smoke1-runs.csv` and `raw/smoke1/`; they are not part of the results.
  - `comp_busy_frac` of the waiting lock now reads: the share of a queue's completion passes that were put off to
    its doorbell turn.
- **Smoke, second pass (20:59-21:03): 14 of 14.** From the start, with the rebuilt libraries. The point that failed
  (`swsqw1x8`, immediate, 16 Mpps) passed: lossless, in order, no refused claim. The three histogram runs printed
  their histograms.
- **The run (21:03-22:19): 312 runs, rc 0.** Blocks M 21:03-21:30, W to 21:43, L to 21:55, I to 22:07, H to 22:19.
  With the smoke 326 runs in `runs.csv`.
  - No run was repeated: all 144 ladder runs (L, I, H) passed the first time.
  - No firmware reset was made. The card expected two or three; the SQ number went from 0x5273 to 0x66bd (a sw-sq
    start takes about 17 SQ numbers, the guard assumes 128).
  - The run was started with `--until 23:10`, 7 minutes after the card's limit of go + 2 h 15 (23:03). It had no
    effect.
  - 0 of 326 runs had a response out of order. No late, foreign or rebased packet in any passing run.
  - 35 of the 36 counter runs at the maxima were lossless; the one that lost packets is today's lock 1x8 through
    NAT. Its counters are used.
  - The control is within one search step of finding 74's sw-sq maxima at every point.
  - Nothing was left running on either host; the prefetcher MSR (0x1A4) was restored by the harness.
- **In the analysis, not in the harness:** `db_busy_frac` and `comp_busy_frac` do not mean the same for the two
  locks, so `analyze_wait.py` derives two columns from them. `db_busy_pass`: for today's lock the attempts that
  found the lock taken a send pass, for the waiting lock the share of the send passes that waited.
  `comp_try_busy`: the share of the completion tries that found the lock taken. `runs.csv` is unchanged.
- **Not done:** the profiles of block M are in `raw/` but were not split by instruction; the immediate-mode maxima
  were not in the request; mu_sq and RSS were not run (quoted from findings 74 and 75).
- **Write-up:** `README.md`, the workbook, finding 76 of `docs/musq-investigation.md`.
