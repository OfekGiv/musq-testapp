# sw-sq stride with a doorbell lock that every queue waits on, against today's try-lock (2026-12-02)

Finding 76 of [docs/musq-investigation.md](../../musq-investigation.md). Request, run card and what was agreed during
the run: [run-card.md](run-card.md). Workbook: [swsq-wait-2026-12-02.xlsx](../swsq-wait-2026-12-02.xlsx).

## The question

The user: "I want to test two new versions of sw solutions. One is similar to swsq stride, but this one waits on the
doorbell lock. It continues posting new WQEs only after submitting the previous with their doorbell. [...] Lets start
with the first version". This is the first version. The second (an extra core that only rings the doorbells) is not
built yet.

## The two locks

Both are the software-shared SQ of the PMD with stride placement (`--sw-sq N --sw-sq-stride`): N TX queues on one
hardware SQ, queue i's k-th slot is slot k x N + i, a done bitmap, and one lock for the doorbell walk and the
completion pass. They differ only in that lock (a compile-time variant of the PMD, `MLX5_SW_SQ_LOCK`).

| | Today's lock (`MUSQ_BUILD=o3sn`, variant 0) | Waiting lock (`MUSQ_BUILD=o3snlk2`, variant 2) |
|---|---|---|
| After a queue marks its slots done | it tries the lock; if another queue holds it, it leaves its slots to that queue and returns | it takes a ticket and waits for its turn |
| Under the lock | walk the done run at the head, ring, move the head | the same |
| Unlock | a locked instruction, then a re-check of the bitmap (finding 46) | a plain store, no re-check |
| When it returns to the application | at once | after its own slots, up to the first one a neighbour has not written, are announced |
| Completion pass | tries the lock; if taken, the pass is not made | tries the lock; if taken, the queue makes the pass under its next doorbell turn |
| PMD's name at start | `ttas + re-check` | `ticket (waiting), the holder completes` |

The wait rule was the user's choice: a queue waits for the lock, not for its neighbours' slots.

**The completion rule changed after the first smoke.** As written on 2026-11-21 the waiting lock's completion pass
only tried the lock. A ticket lock is free only while no queue holds it or waits for it, so at 8 lanes in immediate
mode (16 Mpps) 99.6 % of the passes found it taken: one pass ran per 256 send passes, the ring filled with slots
nobody had completed, 17,652 claims were refused and the run failed on TX refused and late drops. The user chose
"the holder completes" (`MLX5_SW_SQ_COMP_OWED`). With it the same point is lossless, with no refused claim. All
numbers below are with that rule. The first smoke is kept in `smoke1-runs.csv` and `raw/smoke1/`.

## Setup and method

- danger51 (DUT), danger50 (requester). The same app binary source, command line and traffic for both locks; only
  the PMD library differs. The plain `responder_loop`; the PMD reads the SN and places by it
  (`--sn-recovery pmd --sn-source pmd`), its overload guard on.
- One ring of 2, 4 and 8 lanes (lcores 20,22 / 20-26 / 14,16,20-30, even), 4096 slots a lane, one mbuf pool a group
  of 32,767 / 65,535 / 131,071 (checked in every DUT log, as the lock's name is).
- One flow: one SA, 16 connections, 128 B at the application (162 B on the wire), RX and TX burst 32.
- Blocks, as finding 74's:
  - **M:** strict maxima (ladder, bisect, confirm 3 of 3) without work and through NAT, with two counter runs and
    one profile run at each maximum;
  - **W:** strict maxima with 1 us of work a packet;
  - **L:** load ladder 3, 6, 12, 24 Mpps in all, accumulate mode (a send pass per 32 packets), two runs a point;
  - **I:** the same ladder in immediate mode (a send pass per RX burst);
  - **H:** the ladder once more in both modes on builds that time the lock (`o3snlk0s`, `o3snlk2s`).
- A run fails on TX refused, RX lost, late drops, GEN, or any response out of order.
- 326 runs, 20:59-22:19 (14 smoke, 114 search, 36 counter, 18 profile, 144 ladder). No run was repeated, no
  firmware reset was needed.
- mu_sq and RSS were not run; mu_sq's column is quoted from findings 74 and 75 (same day, same host state).
- The control repeats finding 74's sw-sq maxima within one search step: 33.25 / 43.5 / 41 without work (33.5 /
  43.5 / 41 then), 22.75 / 44 / 41.5 through NAT (22.75 / 43.5 / 41), 1.84 / 3.65 / 7.30 with 1 us (the same).

## Results

**Order:** 0 of the 326 runs had a response out of order; the PMD counted no late, foreign or rebased packet in any
passing run. Nothing was stranded.

### Strict maxima

| Work | Lanes | Today's lock, Mpps | Waiting lock, Mpps | mu_sq (quoted) | What stops the next step | CPU busy a core: today's / waiting | Busy cycles a packet: today's / waiting |
|---|---|---|---|---|---|---|---|
| none | 2 | 33.25 | 33.0 | 39.5 | cores | 98.5 / 98.4 % | 141.9 / 142.8 |
| none | 4 | 43.5 | 43.5 | 43.5 | ring's TX | 86.1 / 89.6 % | 189.5 / 197.4 |
| none | 8 | 41 | 41 | 41 | ring's TX | 58.9 / 65.5 % | 275.1 / 306.2 |
| NAT | 2 | 22.75 | 22.75 | 26 | cores | 99.7 / 99.8 % | 151.2 / 150.7 |
| NAT | 4 | 44 | 43.5 | 44 | ring's TX, cores full too | 98.5 / 99.4 % | 156.1 / 159.9 |
| NAT | 8 | 41.5 | 41 | 41.5 | ring's TX | 73.0 / 78.2 % | 265.0 / 294.3 |
| 1 us | 2 | 1.84 | 1.84 | 1.86 | cores | 100 / 100 % | - |
| 1 us | 4 | 3.65 | 3.65 | 3.70 | cores | 100 / 100 % | - |
| 1 us | 8 | 7.30 | 7.30 | 7.40 | cores | 100 / 100 % | - |

- **The maxima are the same.** Six of nine are equal; in three the waiting lock is one search step lower (33.0
  against 33.25, 43.5 against 44, 41 against 41.5). The search step is 0.25 Mpps at 2 lanes and 0.5 at 4 and 8.
- **Where the ring's TX limits (4 and 8 lanes), the waiting lock costs more CPU:** +8 busy cycles a packet at 4
  lanes without work (+4 %), +31 at 8 lanes (+11 %, 65.5 against 58.9 % busy); through NAT +4 and +29. Two of those
  pairs sit one step apart in rate (NAT 1x4 and 1x8).
- **Where the cores limit (2 lanes; any width with 1 us of work) the two cost the same:** +0.9 and -0.5 cycles a
  packet at 2 lanes. With 1 us of work the busy cycles are the clock over the rate (finding 74's lesson), so that
  column is left empty; 0.5-5 % of the send passes waited there.
- Busy cycles are without the work and the NF. A lane that waits for the lock is busy.

The lock at the maxima without work:

| Lanes | Today's: attempts that found the lock taken, a send pass | Waiting: share of the send passes that waited | Completion passes made, a send pass: today's / waiting | Waiting: of them under a doorbell turn |
|---|---|---|---|---|
| 2 | 0.11 | 0.12 | 0.91 / 1.00 | 11 % |
| 4 | 0.37 | 0.43 | 0.62 / 1.00 | 43 % |
| 8 | 0.49 | 0.65 | 0.54 / 1.00 | 61 % |

RTT at a maximum is that of a queue at its limit and differs both ways between the locks (through NAT at 2 lanes
p50 15 us with today's lock and 41 with the waiting lock at the same 22.75 Mpps; at 4 lanes 258 and 162). The
ladders compare latency.

### Accumulate mode against the load (block L)

Busy cycles a packet a core, today's / waiting (difference, +- half the two runs' ranges):

| Offered, Mpps in all | 1x2 | 1x4 | 1x8 |
|---|---|---|---|
| 3 | 578.6 / 588.4 (+9.8 +- 9.2) | 613.0 / 612.8 (-0.2 +- 1.3) | 633.6 / 622.5 (-11.1 +- 7.3) |
| 6 | 479.4 / 480.6 (+1.2 +- 2.4) | 592.3 / 587.6 (-4.7 +- 1.7) | 614.7 / 612.3 (-2.4 +- 2.9) |
| 12 | 297.4 / 295.8 (-1.5 +- 2.4) | 463.1 / 464.7 (+1.6 +- 2.4) | 584.8 / 595.6 (+10.7 +- 1.6) |
| 24 | 178.7 / 176.6 (-2.1 +- 0.2) | 281.7 / 281.2 (-0.5 +- 3.9) | 440.5 / 447.5 (+7.0 +- 0.9) |

- **No difference at 2 and 4 lanes;** at 8 lanes +7 to +11 cycles a packet at 12 and 24 Mpps (about 2 %).
- **RTT is the same** at every point: p50 and p99 within 1 us (for example 1x8 at 24 Mpps: 18 / 21 us on both).
- CPU busy a core is within 1.1 points everywhere.
- How often the lock was waited for (block H): 0.3-14 % of the send passes at 2 lanes, 1-34 % at 4, 4-42 % at 8.
  Mean wait of those that waited: 480-640 cycles at 2 lanes, 490-1050 at 4, 520-1435 at 8; 99 % under 2048 cycles
  at 2 lanes and under 4096 at 4 and 8.
- A doorbell walk holds the lock 107-316 cycles on average with today's lock and 189-343 with the waiting lock; a
  completion pass 31-60 on both. Why the waiting lock's walk holds it longer at low load (221 against 107 cycles at
  1x2, 3 Mpps) was not looked into.

### Immediate mode against the load (block I)

| Lanes | Offered, Mpps | CPU busy a core: today's / waiting | Packets a send pass | Send passes a second, all lanes, M | Busy cycles a packet | RTT p50 / p99, us | Waiting: share that waited, mean wait in cycles |
|---|---|---|---|---|---|---|---|
| 2 | 3 | 86 / 78 % | 1.3 / 1.3 | 2.4 / 2.4 | 1378 / 1240 | 6 / 7, 6 / 7 | 0.39, 470 |
| 2 | 24 | 97 / 96 % | 20.0 / 19.1 | 1.2 / 1.3 | 193 / 191 | 10 / 12, 10 / 12 | 0.18, 520 |
| 4 | 3 | 58 / 98 % | 1.0 / 1.4 | 3.0 / 2.1 | 1851 / 3141 | 6 / 7, 7 / 8 | 1.00, 3030 |
| 4 | 6 | 90 / 100 % | 1.2 / 3.0 | 4.8 / 2.0 | 1431 / 1596 | 7 / 8, 7 / 8 | 1.00, 3020 |
| 4 | 12 | 96 / 100 % | 2.7 / 5.4 | 4.5 / 2.2 | 763 / 796 | 8 / 9, 8 / 10 | 0.98, 2230 |
| 4 | 24 | 90 / 97 % | 7.7 / 10.6 | 3.1 / 2.3 | 361 / 387 | 10 / 12, 10 / 12 | 0.77, 1430 |
| 8 | 3 | 30 / 100 % | 1.0 / 1.5 | 3.0 / 1.9 | 1924 / 6385 | 6 / 7, 9 / 10 | 1.00, 10760 |
| 8 | 6 | 57 / 100 % | 1.0 / 3.3 | 6.0 / 1.8 | 1828 / 3192 | 6 / 8, 10 / 11 | 1.00, 11080 |
| 8 | 12 | 91 / 100 % | 1.4 / 6.5 | 8.9 / 1.9 | 1457 / 1596 | 8 / 10, 11 / 13 | 1.00, 8760 |
| 8 | 24 | 90 / 100 % | 3.2 / 12.4 | 7.6 / 1.9 | 720 / 798 | 10 / 13, 13 / 16 | 1.00, 6290 |

(2 lanes at 6 and 12 Mpps are in the workbook: the two locks are within 5 cycles a packet there.)

- **At 4 and 8 lanes the waiting lock is saturated at every load tested.** It makes about 2 million turns a second
  (1.8-2.3), every send pass waits, and the cores are 97-100 % busy from 3 Mpps on, where today's lock leaves them
  58 % (4 lanes) and 30 % (8 lanes) busy.
- **Why it does not empty at low load:** at 8 lanes a turn round the queue takes about 4 us, and at 3 Mpps a lane
  gets a packet every 2.7 us, so a lane that returns from its turn finds a packet and queues again.
- **A turn costs about 1,200 cycles at 8 lanes** (the eight cores' time over the passes made). The walk holds the
  lock 420-500 of them and a completion pass 40-60 (block H); the rest is the hand-over between cores, which was
  derived, not measured.
- **Today's lock makes up to 8.9 million send passes a second** at 8 lanes: 58-87 % of them find the lock taken,
  leave their slots to the holder and go back to RX.
- **Latency:** the waiting lock adds 3 us at p50 and p99 at 8 lanes (9 / 10 against 6 / 7 us at 3 Mpps, 13 / 16
  against 10 / 13 at 24), 0-1 us at 4 lanes, nothing at 2.
- **All points passed on both locks** (lossless, in order): the waiting lock packs more packets into a pass as the
  load grows (12.4 against 3.2 at 24 Mpps on 8 lanes). The immediate-mode maxima were not measured.
- At 2 lanes the waiting lock is level or slightly cheaper (3-5 cycles a packet at 6-24 Mpps).

### What the waiting lock saves

A send pass has one to two fewer locked instructions (4.9-6.9 against 6.5-7.8 at the maxima without work, 1.4-2.1
fewer on the accumulate ladder): the unlock is a plain store and there is no re-check. It did not show as cycles at
any width.

## Conclusion

- Waiting for the doorbell lock gives the same maximum as today's try-lock at 2, 4 and 8 lanes, with and without
  work, and the same latency and CPU in accumulate mode up to 24 Mpps.
- It costs CPU as the lanes grow: +4 % a packet at 4 lanes and +11 % at 8 at the ring's limit in accumulate mode,
  and all cores full at any load in immediate mode with 4 or 8 lanes, with 3 us more latency at 8.
- It needs a completion rule of its own (the holder completes); with completions that only try the lock it fails
  at 8 lanes.
- It does not come closer to mu_sq: at 2 lanes, where the cores limit, mu_sq sends 39.5 and 26 Mpps against
  33.0-33.25 and 22.75; at 4 and 8 lanes all three stop at the one ring's TX rate.

## Deviations and limits

- **The PMD was changed during the campaign** (the completion rule above), on the user's decision of 20:55; the
  card had "harness only". The control's TX and RX burst routines, completion pass and skip are the same object
  code as the library finding 74 ran (compared function by function after both edits).
- Block H and the build `o3snlk0s` were my addition to the plan (the card's deviation d).
- The card expected two or three gated firmware resets; none was needed (a sw-sq start takes about 17 SQ numbers,
  not the 128 the guard assumes).
- The run was started with `--until 23:10`, 7 minutes later than the card's limit; it ended at 22:19.
- The waiting lock's histogram of the wait counts only the passes that waited.
- One counter run of 36 lost packets (today's lock, 1x8 through NAT); its counters are used.
- Not done: the split of the cost by instruction from the profiles in `raw/` (finding 73's method); the
  immediate-mode maxima; mu_sq and RSS on the same evening.

## Files

- `run-card.md`: the request in the template, the run card, the record of the run.
- `runs.csv` (every run), `points.csv` (the maxima), `hist.csv` (the lock's histograms, a row a queue),
  `analysis.json` / `analysis.txt` (`harness/analyze_wait.py`), `wait.log`, `dry.txt`, `raw/`.
- `smoke1-runs.csv`, `raw/smoke1/`: the first smoke, with the completion rule as written.
- `plot.png` (maxima, CPU, the difference against the lanes, immediate mode), `plot-detail.png` (against the load).
- `harness/wait.py` (over finding 74's `lanes.py`), `analyze_wait.py`, `build_xlsx_wait.py`.
- PMD: `/homes/ofekdg/dpdk-eval/src-elastic/drivers/net/mlx5` (`MLX5_SW_SQ_LOCK`, `MLX5_SW_SQ_COMP_OWED`; backups
  `*.bak-before-sw-lock-2026-12-02`, `*.bak-before-comp-owed-2026-12-02`), built by
  `scripts/build_prom_o3.sh o3snlk<L>[s]-ppw1`. Protocol model:
  `docs/results/lock-stress-2026-11-21/harness/model/swsq_model.cpp` (`-DLOCK=2`, `-DCOMP_OWED=0` for the rule as
  written).
