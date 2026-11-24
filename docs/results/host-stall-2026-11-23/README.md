# The loss bursts: the kernel's machine-check poll stalls every core every 327.68 s (2026-11-23)

Finding 53 in [docs/musq-investigation.md](../../musq-investigation.md). Workbook:
[host-stall-2026-11-23.xlsx](../host-stall-2026-11-23.xlsx). Tools: [harness/stallprobe.c](harness/stallprobe.c)
(the passive probe), [harness/comb.py](harness/comb.py) (checks a campaign's losses against the grid),
[harness/build_xlsx.py](harness/build_xlsx.py).

## Question

Five runs of the elastic-s2 campaign lost a burst of 3,700 to 17,700 packets at RX within one second, all on
mu_sq. What causes them?

## Answer

Not mu_sq. Every 327.68 s the kernel's machine-check poll runs on every CPU of danger51 at the same instant and
keeps each one busy for 0.2 to 0.45 ms. A lane that receives more than its RX ring holds in that time (1,024
packets: above about 2.3 Mpps a lane) misses the rest. Seven runs were hit, one of them on stride.

## Method

No traffic was sent and no host setting changed.

1. **The recorded runs.** Per second and per lane: RX and TX packets, TX refused, slots skipped, doorbells
   (the DUT's CSV); per second: the requester's "Batches capped" and TX counters.
2. **The grid.** The wall-clock time of every 1 s window that missed packets at RX, in all 164 runs of the
   campaign, against the host's boot time (`comb.py`).
3. **A passive probe.** `stallprobe`: a loop that reads the TSC, pinned to one core, prints every gap above 30 µs
   with its time. Five copies for 400 s on CPUs 20, 26, 30 (isolated lane cores), 1 and 31, across two grid
   points. Beside it, once a second, the `MCP` (machine check polls) row of `/proc/interrupts` and the SMI count
   (`perf stat -a -e msr/smi/`).

## Results

**The bursts are on a grid.** Their windows end 6,888, 7,216, 7,544, 15,736, 16,063, 17,374 and 18,029 s after
boot: 21.02, 22.02, 23.02, 48.02, 49.02, 53.02 and 55.02 times 327.68 s.

| Grid point | Run in traffic then | Offered (Mpps) | RX missed in that second |
|---|---|---:|---:|
| 13:43:43 | `M_musq2x4_sh_20_2` | 20 | 3,697 |
| 13:49:10 | `O_swsq2x4s_sh_50_1` (stride) | 50 | 22,780 |
| 13:54:38 | `O_musq2x4_mvf_50_2` | 50 | 26,237 |
| 16:00:15 | `SMOKE2_musq2x4_lf` | 8 | 0 |
| 16:11:10 | `L2_musq2x4_lf_30_2` | 30 | 7,286 |
| 16:16:38 | `O2_musq2x4_mvf_50_2` | 50 | 13,560 |
| 16:38:29 | `L3_musq2x4_ls300_30_1` | 30 | 13,558 |
| 16:49:24 | `O3_musq2x4_mvf_50_2` | 50 | 17,741 |

- **Every grid point inside a run at 20 Mpps or more lost packets; the one at 8 Mpps lost none** (2 Mpps a lane
  for 0.45 ms fits the RX ring). No other window of the day missed packets, apart from the gate's hold, which is
  known and nowhere near the grid.
- **All active lanes lose in the same second, on both rings when two are active,** 565 to 3,390 packets each.
- **The TX refusals and short skips beside three of the bursts are recovery's catch-up,** not a cause: a ring
  that places by SN posts the missed packets as empty slots, and 2,000-3,400 of them on top of a full RX ring
  overflow the lane's 4,096 slots for a moment.
- The first two bursts I listed earlier as "mu_sq only" were five of these seven; the two in an overloaded ring's
  seconds were hidden under its own refusals.

**The probe sees it directly.**

| | 17:27:38.035 | 17:33:05.715 |
|---|---:|---:|
| CPU 20 stalled (µs) | 260 | 272 |
| CPU 26 | 454 | 231 |
| CPU 30 | 440 | 218 |
| CPU 1 | 212 | none above 100 |
| `MCP` on every CPU | 62 → 63 | 63 → 64 |
| SMIs | 0 | 0 |

- The two points are 327.68 s apart. The stalls start at the same instant on every core (17:27:38.034883) and end
  one after another.
- In 400 s the three isolated cores had no other gap above 100 µs.
- **Why 327.68 s:** `check_interval` is 300 s, and the kernel's timer wheel (HZ = 1000) keeps timers that far out
  in steps of 32.768 s. 28 machine-check banks are read on each of 32 CPUs.
- danger50 has the same setting and the same poll count. Its requester lcores show it as "Batches capped" on all
  8 lcores at once, about 3 s after danger51's point in two of the five runs.

## What it means for earlier results

- A run's chance of meeting a grid point is its seconds of traffic / 327.68: 2.4 % for 8 s, 4.6 % for 15 s. Above
  about 2.3 Mpps a lane it then loses a few thousand packets.
- In strict (loss-free) searches such a run fails a rate it would pass. The "isolated failure, rerun once" rule
  has been absorbing these. `comb.py` tells for any recorded campaign whether a loss was on the grid, given the
  boot time.
- In the S1 campaign (finding 51) one run fits the pattern: `F_swsq1x4s_el1_20_1`, 2,282 packets in its third
  second, the run that made "stride, 4 lanes on 1 core" pass only once at 20 Mpps. That boot's time is not
  recorded, so it cannot be checked.

## The fix, applied the same evening

`echo 0 | sudo tee /sys/devices/system/machinecheck/machinecheck0/check_interval` on both hosts (danger51 at
17:40:09, danger50 at 17:45:40). One file sets every CPU. It is lost at a reboot:
`scripts/setup_hugepages_pause.sh` now sets and reports it, the campaign preflight flags a host where the poll is
on, and the host-state table has the row. Corrected errors are still reported by interrupt.

The probe again, across the next grid points of each host (`raw/after-danger51/`, `raw/danger50/`):

| | Poll on | Poll off |
|---|---|---|
| danger51, CPUs 20, 26, 30 (lane cores) | 212-454 µs at 17:27:38 and 17:33:05 | longest gap 48-54 µs in 700 s, across 17:44:01 and 17:49:29 |
| danger51, `MCP` count | +1 at each grid point | still for 700 s |
| danger50, CPUs 4, 10, 14 (requester lcores) | 499-600 µs at 17:44:04.63 | longest gap 49-56 µs in 640 s, across 17:49:32 and 17:55:00 |
| danger50, `MCP` count | 64 → 65 at 17:44:05 | still for 640 s |

- **The stall is gone on both hosts.** The one gap of about 50 µs a core is at the probe's own start.
- danger50's stall with the poll on was longer than danger51's (0.5-0.6 ms against 0.2-0.45 ms).

## Not done

- No traffic run has been repeated with the poll off.
- Why the reads take 0.2-0.6 ms a core was not looked into.
