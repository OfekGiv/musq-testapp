# The PMD's overload guard of the placement by SN (2026-12-02)

Finding 72 of [docs/musq-investigation.md](../../musq-investigation.md). The request, the run card and what was
done during the run are in [run-card.md](run-card.md); the workbook is
[sn-guard-2026-12-01.xlsx](../sn-guard-2026-12-01.xlsx).

**The question.** Finding 71 showed that a mu_sq group at its no-work maximum forwards nothing any more once a
burst of loss has hit it: with the placement by SN every lost packet is an empty slot owed, and near the ring's own
rate the debt is never paid. The user: "Lets build it in the PMD" (the overload guard), and then: recovery needs the
cores to talk to each other, how is that kept cheap? This run tests the guard on the NIC: does it end the collapse,
does the flow stay in order, and what does it cost when nothing is wrong?

## Result in short

The same app as finding 71 (`responder_loop`, `MUSQ_BUILD=o3sn`, one flow, one group of two lanes, burst 32).
Guard on is the PMD's default; off is `--devargs mu_sq_sn_guard=0`. Forwarded = the port's TX rate, Mpps, the mean
of two runs.

| mu_sq 1x2, no work | offered | guard on | guard off |
|---|---|---|---|
| both lane cores stall 1 ms every 2 s, at the maximum | 40.0 | 39.98 | 4.7, most seconds 0; 1 of 2 runs out of order |
| the same at 0.9 of the maximum | 36.0 | 35.98 | 35.84 |
| above the maximum, 1.05 x | 42.0 | 39.74 | 39.93 |
| 1.1 x | 44.0 | 38.44 | 31.7, falling during the run; 1 of 2 out of order |
| 1.2 x | 48.0 | 34.35 | 0.01; out of order |
| 1.35 x | 54.0 | 29.80 | 0.01; out of order |

- **The collapse is gone.** After a stall the group is back at the offered rate within the second, every second, and
  under any load above the maximum it keeps forwarding. Without the guard a mu_sq group stops for good at its
  no-work maximum after one stall, and at 1.2 times the maximum without any.
- **The order holds: 0 of the 32 fixed-rate runs with the guard are out of order, 8 of the 32 without it are.**
  (Without the guard a lane whose debt passes 2^20 slots takes its stream for a new one and leaves the others'
  step.)
- **It costs nothing when nothing is wrong.** The strict maxima with the guard on are finding 71's within one step
  (mu_sq 40.0 / 26.0 / 33.75 against 40.0 / 26.0 / 34.0; sw-sq 33.0 / 22.75 / 28.5 against 33.25 / 22.75 / 28.75),
  and the counters are the same to the third digit: a mu_sq lane still has 0.000 locked loads a packet.
- **Where it is not there yet:** above 1.1 times the maximum mu_sq forwards 34.3 and 29.8 Mpps where its cores
  could carry about 39.7, and between 1.05 and 1.2 times the guard costs 0.5 % (mu_sq) to 2 % (sw-sq) against
  running without it. Both have a known cause in this first version (below).

![plot](plot.png)

## Setup

- DUT danger51, requester danger50, hosts as restored on 2026-12-01 19:52 (no reboot since). Before the run
  danger50 was synced; nothing was changed during it.
- Cases (finding 71's ring cases): `MUSQ_BUILD=o3sn`, `--lcores 20,22 --doca-mode esp_rr --musq-groups 1
  --txd 8192 --esp-decap nic --sn-recovery pmd --sn-source pmd`, `--devargs mu_sq_comp_n=128` (guard on) or
  `mu_sq_comp_n=128,mu_sq_sn_guard=0` (off); sw-sq with `--sw-sq 2 --sw-sq-stride`.
- **D:** `--test-stall-us 1000 --test-stall-every-ms 2000`: both workers spin for 1 ms without polling every 2 s,
  so their RX queues overrun (about 20 thousand packets a lane a stall at 40 Mpps).
- **O:** fixed rates of 1.05, 1.1, 1.2 and 1.35 times finding 71's no-work maximum and 1.2 times its NAT maximum.
- **M:** strict maxima (3 of 3) with the guard on, two counter runs and one `perf record` run each.
- D and O are not judged on loss; a run with any response out of order fails in every block.
- 131 runs, 00:02-00:33: smoke 6, D 24, O 40, M 61. No firmware reset.

## The guard

Not the app's former guard, which let a lane place at its fill count and so lost the order until the group was
realigned. This one (`mlx5_mu_sn.h` in the private PMD copy):

- A gap of up to 256 slots that the ring has room for is paid with empty slots, as before.
- A larger one, or one without room, is dropped instead of paid: the lane asks its group for a **round**. Every
  lane stops posting for about a burst, publishes how many slots it has posted and the row of the SN it would send
  next, and each takes the highest of both as the common new starting point. All lanes change at one row, so the
  ring stays in SN order.
- While its ring is more than half full the lane first **holds back** (takes nothing) until it has drained to
  half, so that a load above the ring's rate costs one round a refill and not one a burst.

What the lanes share: one word a group, the number of the round asked for. A lane reads it once a burst and nobody
writes it unless a round is asked for; a lane's published values are on a cache line of its own that the others
read only in a round. No lock.

## D: a disturbance at a load the group carries

| 1 ms stalls every 2 s | offered | forwarded, on | off | lowest second, on | off | empty slots a run, on | off | out of order, on | off |
|---|---|---|---|---|---|---|---|---|---|
| mu_sq, no work | 40.0 | 39.98 | 4.7 | 39.96 | 0.0 | 9.7 thousand | 218 million | 0 of 2 | 1 of 2 |
| mu_sq, no work | 36.0 | 35.98 | 35.84 | 35.97 | 35.67 | 3.3 thousand | 1.2 million | 0 | 0 |
| mu_sq, NAT | 26.0 | 25.99 | 25.97 | 25.98 | 25.94 | 3.4 thousand | 229 thousand | 0 | 0 |
| sw-sq, no work | 33.25 | 33.23 | 33.14 | 33.21 | 32.98 | 54 thousand | 815 thousand | 0 | 0 |
| sw-sq, no work | 29.75 | 29.73 | 29.69 | 29.72 | 29.65 | 1.3 thousand | 387 thousand | 0 | 0 |
| sw-sq, NAT | 22.75 | 22.74 | 22.74 | 22.73 | 22.71 | 3.0 thousand | 159 thousand | 0 | 0 |

- With the guard the group loses what the stall itself costs (1 ms in 2 s is 0.05 %) and about a thousand packets
  a run that a round drops as late. Second by second mu_sq at 40 Mpps reads 39.96, 40.0, 39.96, 40.0, 39.96;
  without the guard 0, 0, 10.4, 0, 4.2.
- Also where nothing collapses the guard is the better recovery: a round instead of 0.2-1.2 million empty slots.

## O: a load above the maximum

| forwarded, Mpps (guard on / off) | 1.05 x | 1.1 x | 1.2 x | 1.35 x | NAT, 1.2 x |
|---|---|---|---|---|---|
| mu_sq 1x2 (offered 42 / 44 / 48 / 54; NAT 31) | 39.74 / 39.93 | 38.44 / 31.7 | 34.35 / 0.01 | 29.80 / 0.01 | 25.33 / 25.35 |
| sw-sq 1x2 (offered 34.75 / 36.5 / 39.75 / 44.5; NAT 27.25) | 32.47 / 32.70 | 30.75 / 31.27 | 29.16 / 29.77 | 27.60 / 25.4 | 21.3 / 21.6 |

- **mu_sq without the guard is gone from 1.2 times its maximum** and already unstable at 1.1 (one run fell to 0
  in its last seconds); with it the group forwards at every load, in order.
- **Up to 1.05 times, and through NAT, no round is taken** (the cores are the limit, the lost packets' slots are
  paid as before); the guard then costs 0.5 % on mu_sq and 0.7-2 % on sw-sq. The cause: this version asks the ring
  for its room before every gap it pays, which on sw-sq reads a word the completing core writes.
- **From 1.2 times mu_sq falls short of what its cores carry** (34.3 and 29.8 where 39.7 would be the cores'
  rate). The cause: the two lanes hold back at different moments, so their slot counts drift apart and each round
  posts the difference as empty slots (7.5 million a run at 48 Mpps), and 1.3-2.2 million packets a run are
  dropped as late.
- sw-sq does not collapse without the guard at these loads (its empty slots cost the NIC less); at 1.35 times it
  goes out of order without it (both runs) and is in order with it.

## M: what the guard costs when nothing is wrong

| Strict maximum, guard on (finding 71, no guard) | Mpps | cycles a packet a core | locked loads a packet | ownership requests answered HITM | HITM loads |
|---|---|---|---|---|---|
| mu_sq, no work | 40.0 (40.0) | 119.8 (119.8) | 0.000 (0.000) | 0.305 (0.306) | 0.001 (0.001) |
| mu_sq, NAT | 26.0 (26.0) | 184.2 (184.2) | 0.000 (0.000) | 0.314 (0.310) | 0.001 (0.001) |
| mu_sq, LB | 33.75 (34.0) | 141.9 (140.9) | 0.000 (0.000) | 0.307 (0.308) | 0.002 (0.001) |
| sw-sq, no work | 33.0 (33.25) | 145.2 (144.1) | 0.211 (0.210) | 0.288 (0.288) | 0.100 (0.099) |
| sw-sq, NAT | 22.75 (22.75) | 210.5 (210.5) | 0.214 (0.214) | 0.289 (0.293) | 0.091 (0.089) |
| sw-sq, LB | 28.5 (28.75) | 168.1 (166.6) | 0.212 (0.211) | 0.285 (0.293) | 0.096 (0.095) |

Three of the six maxima are equal and three one step lower, which is the search's resolution; every point is in
order. The lanes read one shared word a burst and write nothing shared: no locked instruction and no line that
moves between the cores is added.

## What is open in the guard

1. **Ask for the ring's room only when a payment comes back short**, not before every gap: removes the 0.5-2 %
   between 1.05 and 1.2 times the maximum.
2. **Hold back as a group**, not lane by lane: the lanes' slot counts then stay together and a round has nothing
   to pad; this is what the mu_sq points from 1.2 times lose.
3. **A jump of more than 2^20 slots** (a new stream) is still taken by each lane alone; with the guard it should
   be a round. With the guard on no debt gets that large, so it did not occur here.
4. **The number of rounds is not in this run's logs**: the app prints that row only with its own guard option. The
   rounds show in their pads and late drops. To be fixed in the app's report.
5. No idle pad yet: up to 721 packets were left in the ring at the end of an overloaded run.

## Limits

- One flow, one group of two lanes, burst 32; the disturbance is the app's stall injector.
- The cost of a round itself (the cache lines read from the other lanes) is not measured; rounds are too rare to
  show in the maxima.
- 2 of the 12 counter runs at the maxima lost packets (95 and 9, sw-sq through NAT).

## Files

- `runs.csv` (131 runs), `points.csv` (6 maxima), `analysis.json`, `guard.log`, `run.out`, `smoke.out`, `dry.txt`,
  `raw/`.
- `harness/guard.py` (a layer over finding 68's `cost.py`), `harness/analyze_guard.py`,
  `harness/build_xlsx_guard.py`, `go.sh`.
- The code: `mlx5_mu_sn.h` (the group record, `mlx5_mu_sn_ask`, `mlx5_mu_sn_round`, the hold-back) and
  `mlx5_mu_sn_room_cb` in `mlx5_tx.c` of `/homes/ofekdg/dpdk-eval/src-elastic/drivers/net/mlx5/`; the model tests
  `test/model/sn_model.cpp` (the ring as the limit) and `test/model/mu_sn_threads.cpp` (a thread a lane, also under
  ThreadSanitizer).
