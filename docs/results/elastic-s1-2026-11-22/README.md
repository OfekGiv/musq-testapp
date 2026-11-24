# S1 of the elastic layout on the NIC: lanes handed between cores, 4 lanes against 8 (2026-11-22)

Finding 51 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[elastic-s1-2026-11-22.xlsx](../elastic-s1-2026-11-22.xlsx). Harness: [harness/s1.py](harness/s1.py) (runs),
[harness/build_xlsx.py](harness/build_xlsx.py) (workbook and plots).

## Questions

1. What does the elastic loop (`--elastic`) cost against `responder_loop` when the layout is fixed, every lane on
   its own core?
2. What does a group carry on fewer cores than lanes: 1 and 2 cores on a ring of 4 lanes, 1, 2 and 4 cores on a
   ring of 8? Finding 49 measured one core's TX side only (`--tx-lanes`); here the core also polls the L RX queues.
3. Are lanes handed from core to core under load without loss, reorder or stuck packets, and how long does a
   hand-over take?
4. Finding 49's open point: does one core on 8 lanes fail because of the lanes or because of a 524 K-mbuf pool?

The decision behind it: how many lanes a group should have (4 or 8) when cores join and leave by load.

## Setup

- **DUT (danger51):** `MUSQ_BUILD=o3`, `--pkts-per-wqe 1 --rxd 1024`, main lcore 18, `--doca-mode esp_rr`,
  `--devargs mu_sq_comp_n=128` (mu_sq also `--db-wqes 128`), `--work fixed:0`, no NF. The ESP header is kept to the
  application (`--esp-decap none`): recovery reads the SN from it.

  | Case | Layout | Lcores | `--txd` |
  |---|---|---|---|
  | `musq2x2`, `swsq2x2s` | 2 rings x 2 lanes | 20,22,24,26 | 8192 |
  | `musq1x4`, `swsq1x4s` | 1 ring x 4 lanes | 20,22,24,26 | 16384 |
  | `musq1x8`, `swsq1x8s` | 1 ring x 8 lanes | 14,16,20,22,24,26,28,30 | 32768 |

  `swsq...s` = `--sw-sq N --sw-sq-stride`.
- **Requester (danger50):** 8 lcores, ESP encrypted by the NIC (`--esp-encap hw`), one SA per ring (2x2: sources
  1.1.1.1 and 1.1.1.2, one per group by `--hash-probe`), 162 B on the wire, 1 s of warm-up and 7 s.
- **Variants,** appended to the DUT command. A trailing `r` adds
  `--sn-recovery on --sn-guard-ms 10 --sn-idle-pad-us 300`.

  | Variant | Options | Meaning |
  |---|---|---|
  | `resp` | none | `responder_loop`, the fixed layout |
  | `el` | `--elastic` | the elastic loop, every lane on its own core |
  | `el1`, `el2`, `el4` | `--elastic --elastic-start 1` / `2` / `4` | 1, 2 or 4 cores serve the group, the others are parked |
  | `up` | `--elastic --elastic-start 1 --reconf 2:0=2,4:0=4` | 1x4: 1 → 2 → 4 cores |
  | `ud` | `--elastic --elastic-start 1 --reconf 1.5:0=2,2.5:0=4,3.5:0=2,4.5:0=1,5.5:0=4` | 1x4: up, down, up |
  | `up8` | `--elastic --elastic-start 1 --reconf 1.5:0=2,3:0=4,4.5:0=8` | 1x8: 1 → 2 → 4 → 8 cores |
  | `g2` | `--elastic --elastic-start 1 --reconf 2:0=2,2.5:1=2,4:0=1,4.5:1=1,5.5:0=2,5.5:1=2` | 2x2: both groups up, down, up |

  The `--reconf` times count from the first packet.
- **Pools** (from the DUT logs). mu_sq under `resp` has a pool per lcore: 16,383 mbufs each at 2x2, 32,767 at 1x4,
  65,535 at 1x8. Stride in both loops, and mu_sq under `--elastic`, have one pool per group: 32,767 mbufs at 2x2,
  65,535 at 1x4, 131,071 at 1x8. The static comparison of mu_sq includes that difference: it is part of the elastic
  layout.
- **Hosts.** Both rebooted on 2026-11-22 about 11:20; host state restored at 13:45 from the host-state table
  (hugepages, mounts, pause off, NUMA balancing off, governor, IRQs off the lane CPUs). No VF, no other user.

## Method

| Block | Runs | Schedule |
|---|---|---|
| S, static cost | 40 | 2x2 at 58.95 Mpps and 1x4 at 30 Mpps: `resp`, `el`, `respr`, `elr`; 1x8 at 30 Mpps: `resp`, `el` |
| F, fewer cores | step-up | per (case, cores): from 12 Mpps by 4 until both runs at a rate fail, at most 40; case by case |
| H, hand-overs | 32 | 1x4 at 12 Mpps: `up`, `ud`, `upr`, `udr`; 2x2 at 20 Mpps: `g2`, `g2r`; 1x8 at 12 Mpps: `up8`, `up8r` |
| P, the pool | 2 | `musq1x8 el1 --pool-size 524287` at 16 Mpps |

- 2 runs per point, a fresh DUT start every run.
- **Verdict** (the test-request template's): a run fails on TX refused, RX lost (NIC discards included) or the
  generator below 98 % of the target, in the steady 1 s windows (offered ≥ 98 % of the top, first and last dropped).
  Order (the requester's ESP SN check), stuck packets and whole-run losses are measured, not gates.
- **The group's busy cycles a packet** = the busy cycles of all the group's cores / the packets they received, over
  the steady windows. `build_xlsx.py` derives it from the raw per-run CSVs; the harness's `cyc_per_pkt` is the mean
  of the cores' own figures and counts a parked core as 0.
- F's step is 4 Mpps, so each maximum is known to within 4 Mpps.

## Smoke

Six runs at 8 Mpps before the campaign (`smoke.out`, `smoke-rerun.out`).

- Five passed every condition: verdict, 0 reorders, nothing stuck, all scheduled hand-overs done and none failed
  (4, 11, 12 and 12), no slot skipped with recovery on.
- The first, `musq2x2 el`, the first DUT start after the reboot, counted 8 packets lost at RX and 6 more frames on
  the wire than the application sent, against a tolerance of 2 stray frames. No test packet was missing in it: the
  requester saw 0 SN gaps and 0 reorders, the application sent exactly what it received, the lanes of each group
  differ by at most one packet. Both ports were down before that run. With the user's agreement it was rerun once
  and passed with 0 lost, 0 stuck, 0 reorders.

## Results

202 runs between 14:15 and 15:31 (S 40, F 128, H 32, P 2), no firmware reset, nothing stopped the campaign.
`plot.png`: forwarded against offered on fewer cores than lanes. `plot-detail.png`: the group's busy cycles a packet,
the static cost, the hand-over times.

![forwarded on fewer cores than lanes](plot.png)

### 1. Static cost: the elastic loop costs at most 2.6 cycles a packet

Busy cycles a packet, mean of 2 runs; the two runs of a point differ by up to 2.0.

| Case, rate | `responder_loop` | elastic loop | Difference | with recovery: `responder_loop` | elastic loop | Difference |
|---|---:|---:|---:|---:|---:|---:|
| mu_sq 2x2, 58.95 Mpps | 106.8 | 108.4 | +1.6 | 122.6 | 124.8 | +2.2 |
| stride 2x2, 58.95 Mpps | 130.5 | 130.3 | −0.2 | 144.7 | 146.6 | +1.9 |
| mu_sq 1x4, 30 Mpps | 165.0 | 165.4 | +0.4 | 178.5 | 181.1 | +2.6 |
| stride 1x4, 30 Mpps | 195.6 | 196.3 | +0.7 | 210.0 | 212.2 | +2.3 |
| mu_sq 1x8, 30 Mpps | 291.1 | 274.1 | −17.0 | | | |
| stride 1x8, 30 Mpps | 304.8 | 305.4 | +0.6 | | | |

- All 40 runs pass, in order, with nothing stuck and nothing lost.
- Without recovery the difference is inside the run-to-run spread. With recovery it is +1.9 to +2.6 in all four
  cases, 1 to 2 %.
- mu_sq 1x8 is 17 cycles cheaper in the elastic loop. The pools differ there: `responder_loop` has eight pools of
  65,535 mbufs, the elastic loop one of 131,071. The stride case has the same pool in both loops and differs by 0.6,
  so the pool is the likely cause; it was not separated.

### 2. Fewer cores than lanes

Highest rate in Mpps (step 4, so each is known to within 4). "In order" adds to the verdict: 0 reorders and no packet
lost or refused in the whole run.

| Engine | Lanes | Cores | Both runs pass, in order | Both runs pass | Forwarded when overloaded | First failing rate, limit |
|---|---:|---:|---:|---:|---:|---|
| mu_sq | 4 | 1 | 20 | 20 | 24.0 | 28, RX |
| mu_sq | 4 | 2 | 40 (the cap) | 40 (the cap) | not reached | none |
| mu_sq | 8 | 1 | 16 | 16 | 17.6 | 20, RX |
| mu_sq | 8 | 2 | 36 | 36 | 32.2 | 40, TX |
| mu_sq | 8 | 4 | 36 | 36 | 32.8 | 40, TX |
| stride | 4 | 1 | 16 | 16 | 22.0 | 24, RX |
| stride | 4 | 2 | 36 | 36 | 37.8 | 40, TX and RX |
| stride | 8 | 1 | 16 | 20 | 20.0 | 24, RX |
| stride | 8 | 2 | 32 | 32 | 32.0 | 40, TX and RX |
| stride | 8 | 4 | 36 | 36 | 32.4 | 40, TX |

- **One core serves a whole group.** On 4 lanes it carries 20 Mpps (mu_sq) and 16 (stride) in order, and forwards
  24.0 and 22.0 when overloaded, at 100 and 109 busy cycles a packet. Finding 49's 26 Mpps was the TX side alone
  (one RX queue); a plain core carried 32.
- **8 lanes cost one core more:** mu_sq 16 Mpps and 17.6 when overloaded (136 cycles a packet against 100), stride
  16 and 20.0 (120 against 109).
- **Two cores bring a 4-lane mu_sq ring to 40 Mpps** with the cores at 93 %. The ring's own limit is 42-46
  (findings 25 and 39), so cores 3 and 4 add little at 0 ns of work.
- **An 8-lane ring stops between 36 and 40 Mpps on TX refusals,** the same on 2 and on 4 cores (4 cores are at
  72-80 %). Overloaded at 40 it forwards 32-33, less than the 36 it carries cleanly.
- **A loss when traffic starts leaves the run out of order.** Four runs pass the verdict but lost 981-4,143 packets
  in the second the traffic started, with the core at 99.9-100 %: `musq1x4 el1` at 24 (run 1), `swsq1x8s el1` at 20
  (both runs), `swsq1x8s el2` at 36 (run 2). From there 36-68 % of the packets arrive out of order and 35-670 stay
  stuck at the end. This block ran without recovery; it is the misalignment recovery is for. All other passing runs
  have 0 reorders and nothing stuck.
- **Busy % does not show the load of a core that serves several lanes:** one core is 96-99 % busy at 12 Mpps, half
  of what it carries. The mean RX burst does: 4.8 packets at 12 Mpps, 11 at 16, 21 at 20, 30-31.5 of 32 at the
  limit (mu_sq, 4 lanes).

### 3. Hand-overs under load

| Case, rate | Schedule | Runs | Hand-overs | Failed | Time p50 (µs) | Longest (µs) |
|---|---|---:|---:|---:|---:|---:|
| mu_sq and stride 1x4, 12 Mpps | 1 → 2 → 4 cores | 8 | 32 | 0 | 1.3-2.0 | 4.5 |
| mu_sq and stride 1x4, 12 Mpps | 1 → 2 → 4 → 2 → 1 → 4 | 8 | 88 | 0 | 1.2-1.6 | 3.6 |
| mu_sq and stride 2x2, 20 Mpps | both groups 1 → 2 → 1 → 2 | 8 | 48 | 0 | 1.2-2.2 | 3.1 |
| mu_sq and stride 1x8, 12 Mpps | 1 → 2 → 4 → 8 | 8 | 96 | 0 | 1.4-1.7 | 5.5 |

- **264 hand-overs in 32 runs, none failed.** Every run forwards everything offered: 0 packets lost or refused in
  the whole run, 0 reorders, nothing stuck.
- Half of the runs have recovery on: no slot skipped, no guard trip.
- A hand-over (release, acknowledge, acquire, acknowledge) takes 1.2-2.2 µs at the median of a run and 5.5 µs at
  most.

### 4. The pool (finding 49's open point)

One core on 8 mu_sq lanes at 16 Mpps, 2 runs each.

| Pool | Verdict | Forwarded (Mpps) | TX refused | Reordered | Busy cycles a packet |
|---|---|---:|---:|---:|---:|
| the group's own, 131,071 mbufs | 2 of 2 pass | 16.00 | 0 | 0 | 149.3 |
| `--pool-size 524287` | 0 of 2 pass | 15.5-15.8 | 1.5-3.1 % | 31-34 % | 149.6 |

- **The 524 K pool makes the failure at 16 Mpps, not the 8 lanes.** With the group's own pool the same layout
  passes in order.
- The core costs the same in both (149 cycles a packet); the ring refuses packets. Finding 33 saw a too-large pool
  slow a shared ring the same way.
- Finding 49's 8-lane run (`--tx-lanes 8`, one RX queue) failed on NIC discards, not TX refusals. It was not rerun
  with a small pool.
- 8 lanes still cost one core more than 4 with the right pool (section 2).

## What it says about 4 against 8 lanes

At 0 ns of work, 4 lanes are better at every point measured:

| | 4 lanes | 8 lanes |
|---|---|---|
| One core, in order (Mpps) | mu_sq 20, stride 16 | mu_sq 16, stride 16 |
| One core, overloaded (Mpps) | mu_sq 24.0, stride 22.0 | mu_sq 17.6, stride 20.0 |
| Two cores (Mpps) | mu_sq 40 or more, stride 36 | mu_sq 36, stride 32 |
| The ring's limit (Mpps) | above 40 (mu_sq) | between 36 and 40 |

What 8 lanes are for, cores 5 to 8 when a packet needs heavy work, was not in this test.

## Deviations from the request

1. The run card's dry-runs used the O2 development build, because the `-o3` binaries were stale and a rebuild had to
   wait for the go. They were repeated on `-o3` after the rebuild: 50 of 50 command lines resolve.
2. The run card counted 41 DUT command forms; there are 47, and 3 requester forms.
3. The smoke's first case was rerun once (section Smoke), agreed.
4. Block F runs case by case, both runs of a rate before the next rate, because the next rate depends on the result.
5. The pools of the two loops differ for mu_sq (Setup). It is part of the elastic layout.
6. Added in the write-up: the "in order" column of section 2 and the mean RX burst. Both come from data every run
   already records; the verdict and the step-up's stop rule are the agreed ones.

## Not measured

- Per-packet work above 0 ns, where 8 lanes could pay.
- 3 cores on 8 lanes. The capacity rule makes it a useful step, but the application accepts only core counts that
  divide the lanes.
- Hand-overs above 20 Mpps or on a full core.
- Block F with recovery on.
