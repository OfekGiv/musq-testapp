# Test request and run card: what holds one mu_sq ring of 8 lanes at 34 Mpps (2026-12-02)

Shown to the user before any host is touched; the run starts on their "go". After finding 74 the user: "musq1x8
throughput drops while swsq1x8 gives better throughput". Asked whether they wanted the run card for a short test of
it: "yes".

## The request in the template (A-H)

**A. Purpose and control**
- Question: what holds one mu_sq ring of 8 lanes at 34 Mpps where 4 lanes send 43.5: the 8 lanes, the ring's depth
  (32768 slots), or the app's mbuf pools (8 pools of 65,535 at that depth)?
- Decision it informs: whether "8 lanes send less than 4" is a property of mu_sq or of the app's pool sizing
  (`pool_size_for` in `src/bringup.cpp`), and how the 1x8 row of finding 74 is to be read.
- Mode: full run. Confirm before run: yes. Time budget: about 12 min (48 runs at 15.5 s; more if a search has to
  walk far from its start); no run starts 45 min after the start.
- Stop and ask if: the smoke fails; a ring run is out of order; the DUT makes other pools than the case's (the
  harness stops by itself); a harness bug would change results; a host problem; anything outside this card.
- Allowed changes: harness only. Nothing in `src/` or in a PMD tree, no rebuild.
- Firmware reset: gated. The SQ numbers are at 0x42ab: room for 245 starts, 48 needed.
- Host restore: nothing to restore (both hosts up since 13:45, restored at 16:34, the preflight of 18:36 is clean).

**B. Cases** (DUT danger51; finding 74's musq1x8 and swsq1x8 lines, only `--txd` and `--pool-size` differ:
`MUSQ_BUILD=o3sn`, plain `responder_loop`, lcores 14,16,20,22,24,26,28,30, main lcore 18, 1 packet a WQE,
accumulate mode, `--rxd 1024`, bursts of 32, `--work header` without work, no NF, ESP stripped by the NIC)

| id | design | ring (`--txd`) | pools | mbufs in all | why |
|---|---|---|---|---|---|
| musq1x8_t32k | mu_sq 1x8 | 32768 (4096 a lane) | derived: 8 x 65,535 | 524 K | finding 74's point again (34) |
| musq1x8_t32k_p16k | mu_sq 1x8 | 32768 | `--pool-size 16383`: 8 x 16,383 | 131 K | the deep ring with small pools |
| musq1x8_t8k | mu_sq 1x8 | 8192 (1024 a lane) | derived: 8 x 16,383 | 131 K | the shallow ring (findings 16, 18: 41.5-42.5) |
| musq1x8_t8k_p64k | mu_sq 1x8 | 8192 | `--pool-size 65535`: 8 x 65,535 | 524 K | the shallow ring with large pools |
| swsq1x8_t32k | sw-sq 1x8, stride | 32768 | derived: 1 x 131,071 | 131 K | finding 74's point again (41) |
| swsq1x8_t32k_p512k | sw-sq 1x8, stride | 32768 | `--pool-size 524287`: 1 x 524,287 | 524 K | sw-sq with mu_sq's amount of mbufs |

Fairness: as listed (8 cores each).

**C. Traffic** (requester danger50, as finding 74's ring cases): 8 lcores, one flow of 16 connections
(`--sport 1025-1040`), one SA, ESP by the requester's NIC, 128 B at the application = 162 B on the wire,
`--rx-steer rss`, warm-up 1 s + 7 s. Every lane gets 1/8.

**D. Load schedule:** a strict search a case, case by case: from 34 (the two cases with 65,535-mbuf pools), 42
(the two with 16,383) and 41 Mpps (sw-sq); resolution 0.5 at 40 Mpps and above and 0.25 below (set by the start);
ladder step 4 x; 3 of 3.

**E. Verdict:** the steady 1 s windows: TX refused, RX missed or NIC discards (> 2), late drops (> 2), GEN (offered
< 98 %), ORDER (any response out of order).

**F. Recorded:** the defaults, the pools the DUT made (from its log), CPU busy and busy cycles a packet a core,
RTT, what the step above the maximum fails on, the PMD's order counters, sw-sq's shared-SQ counters.

**G. Display:** workbook `docs/results/lanes8-pool-2026-12-02.xlsx` (Summary, Runs; values only): bar; x: case; y:
max lossless Mpps; labels: value and what limits. Chat summary: one table and 3-5 bullets. Compared against
findings 16, 18, 33, 45 and 74.

**H. Write-up:** `docs/results/lanes8-pool-2026-12-02/` (README, raw/, harness/), the next finding (75), a line
under finding 74, memory. No commit.

## Run card

1. **Cases.** `harness/pool8.py dry`: 12 of 12 `--dry-run` rc 0 (`dry.txt`). The DUT lines:

   ```
   musq1x8_t32k        MUSQ_BUILD=o3sn scripts/run.sh --stats-interval 1 --stats-csv <csv> --main-lcore 18 --lcores 14,16,20,22,24,26,28,30 --doca-mode esp_rr --musq-groups 1 --pkts-per-wqe 1 --rxd 1024 --txd 32768 --devargs mu_sq_comp_n=128 --esp-decap nic --rx-burst 32 --tx-burst 32 --sn-recovery pmd --sn-source pmd --work header
   musq1x8_t32k_p16k   ... --txd 32768 --pool-size 16383 ...
   musq1x8_t8k         ... --txd 8192 ...
   musq1x8_t8k_p64k    ... --txd 8192 --pool-size 65535 ...
   swsq1x8_t32k        the first line with --sw-sq 8 --sw-sq-stride after --esp-decap nic
   swsq1x8_t32k_p512k  the same with --txd 32768 --pool-size 524287
   ```

   The requester line (`--rps` = the rate / 8):

   ```
   scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 --traffic esp --esp-encap hw --src-ips 1.1.1.1 --frame-size 162 --dst-ip 2.2.2.2 --sport 1025-1040 --dport 12345 --rx-steer rss --devargs mprq_en=1,rxqs_min_mprq=1 --rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps <R>
   ```

2. **Schedule** (`harness/pool8.py plan`): smoke 6 runs (every case at 16 Mpps), then 6 strict searches of about 7
   runs: about 48 runs, 12 min.
3. **Verdict.** As E.
4. **Checks first.**
   - Preflight (18:36, read only): both hosts ready (hugepages, pause frames off, machine-check poll off,
     governor, `numa_balancing`, IRQ affinity; both o3sn binaries current), nobody logged in, no `musq-testapp` on
     either host, no VF, nothing of michlpd, SQ numbers at 0x42ab.
   - Smoke, stopping at the first failure: lossless and in order at 16 Mpps; all 8 cores receive, their shares
     within 1 %; the requester matches its requests and prints its RTT table; the DUT log says that the PMD reads
     the SN and places by it; the PMD counts no late, foreign or rebased packet; sw-sq reports its shared-SQ
     counters; **the DUT log shows the case's pools** (checked in every run of the campaign too).
5. **Outputs.** As G and H; `runs.csv`, `points.csv`, `raw/`.
6. **Deviations, and what each outcome would mean.**
   - a. **Not the test named in the chat** (both designs at `--txd 8192` and `16384`). That one would have changed
     the ring's depth and the pools together: under the plain loop every mu_sq lcore gets a pool sized from `--txd`
     as if it could hold the whole ring, so at `--txd 32768` mu_sq 1x8 has 8 x 65,535 mbufs (524 K) where mu_sq 1x4
     has 4 x 32,767 and sw-sq 1x8 one pool of 131,071 (today's DUT logs). Finding 33 saw a 262 K pool slow the
     NIC's sending from a shared SQ to a third. So: ring depth x pool size for mu_sq (2 x 2), and sw-sq with its
     own pool and with mu_sq's amount. `--txd 16384` is dropped.
   - b. Two cases repeat finding 74's points: they check this harness and the hosts.
   - c. No counter runs and no profile at the maxima: the question is the rate.
   - d. The build is o3sn with the plain loop and the PMD's recovery and guard, as finding 74, not the template's o3.
   - e. A pool of 16,383 for a lane of 4096 slots: a lane holds at most its 4096 slots, its 1024 RX descriptors, a
     burst and its cache, about 6,000 mbufs. An allocation failure would show as RX missed in the smoke.
   - f. The resolution is 0.25 Mpps for the searches that start at 34 and 0.5 for those from 41-42, as in finding 74.
   - **Reading:** `t32k_p16k` and `t8k` at 42-44 with `t8k_p64k` at 34: the pools hold the ring back, 8 lanes cost
     nothing, and the fix is the pool sizing. `t32k_p16k` at 34 with `t8k` at 42: the ring's depth. All mu_sq
     cases at 34: the 8 lanes on this build, and findings 16 and 18's 42 belong to the older one. `swsq_t32k_p512k`
     below 41: the same holds for sw-sq, which is spared only by its smaller pool.

## Agreed and done during the run

- **The go.** The user, 18:38: "go", on this card.
- **Smoke: 6 of 6** (18:38-18:40): every case lossless and in order at 16 Mpps, all 8 cores receiving within 1 %,
  the pools as the card lists them.
- **The run: 18:40-18:52,** 47 runs of 6 searches (53 with the smoke; the card estimated 48). No stop, no rerun,
  no firmware reset (SQ numbers at 0x43af at the start); MSR 0x1A4 restored; nothing left running on either host.
- **Order:** 0 of the 53 runs had a response out of order.
- **Pools:** every run's DUT log showed the case's pools (8 x 65,535, 8 x 16,383, 1 x 131,071, 1 x 524,287).
- **Deviations:** none during the run. The search of `swsq1x8_t32k_p512k` took 16 runs (it started at 41 Mpps and
  the maximum is 20.5), with the resolution of its start, 0.5 Mpps.
- **The two repeats of finding 74:** mu_sq 1x8 33.75 Mpps (34 there, one step of 0.25), sw-sq 1x8 41 (41).
- **Outcome, in the card's terms:** the pools. `t32k_p16k` and `t8k` reach 41 and `t8k_p64k` stays at 33.5, so the
  depth changes nothing; sw-sq with 524 K mbufs falls to 20.5.

---

# Second request the same evening: block E, mu_sq 1x8 with the small pools through NAT and with 1 us of work

Shown to the user before any host was touched. The user, after finding 75 and the answer on why the pools matter:
"Lets update the histogram with the correct 1x8 so we can really compare all cases". The no-work bar of finding 74's
chart was replaced offline by this campaign's `musq1x8_t32k_p16k` (41); its NAT and 1 us bars had only been measured
with the large pools.

## The request in the template (A-H)

**A. Purpose and control**
- Question: what does one mu_sq ring of 8 lanes carry through NAT and with 1 us of work a packet when its pools are
  8 x 16,383 instead of 8 x 65,535?
- Decision it informs: the mu_sq 1x8 bars of finding 74's chart.
- Mode: full run. Confirm before run: yes. About 22 runs, 6 min; no run starts 30 min after the start.
- Stop and ask if: the smoke fails; a run is out of order; the DUT makes other pools; a harness bug would change
  numbers; a host problem; anything outside this card.
- Allowed changes: harness only. Nothing in `src/` or in a PMD tree, no rebuild.
- Firmware reset: gated; not expected (the SQ numbers at 0x4bbf: room for about 200 starts, 22 needed).
- Host restore: nothing to restore (preflight 19:26 clean).

**B. Case:** `musq1x8_t32k_p16k` (finding 74's mu_sq 1x8 line and `--pool-size 16383`), through NAT and with 1 us of
work a packet.

**C. Traffic:** as finding 74 and block D: one flow of 16 connections, one SA, 128 B at the application (162 B on
the wire), 8 requester lcores, warm-up 1 s + 7 s; 1 us of work = `--service-time fixed:1000` in the request.

**D. Load schedule:** a strict search each (3 of 3): NAT from 41 Mpps at 0.5 Mpps resolution, 1 us from 7.4 at 0.1.

**E. Verdict:** as block D (steady 1 s windows: TX refused, RX missed or NIC discards > 2, late drops > 2, offered
< 98 %, any response out of order).

**F. Recorded:** the defaults, the pools from the DUT log, CPU busy and busy cycles a packet a core, RTT, what the
next step fails on, the two counter runs at each maximum (and at the no-work maximum of block D).

**G. Display:** finding 74's chart and workbook rebuilt with these points; chat: one table and a few bullets.

**H. Write-up:** the runs in this directory; the tables of finding 74 and of its README; a block under finding 75;
memory. No commit.

## Run card

1. **Command lines** (`harness/pool8.py dry --blocks E`: 4 of 4 `--dry-run` rc 0, `dry-E.txt`):

   ```
   DUT, NAT   MUSQ_BUILD=o3sn scripts/run.sh --stats-interval 1 --stats-csv <csv> --main-lcore 18 --lcores 14,16,20,22,24,26,28,30 --doca-mode esp_rr --musq-groups 1 --pkts-per-wqe 1 --rxd 1024 --txd 32768 --pool-size 16383 --devargs mu_sq_comp_n=128 --esp-decap nic --rx-burst 32 --tx-burst 32 --sn-recovery pmd --sn-source pmd --nf nat --nf-pop-file /homes/ofekdg/musq-testapp/docs/results/heavy1-nat-2026-11-13/nat-table.dst --work header
   DUT, 1 us  the same without --nf nat --nf-pop-file ...
   requester  scripts/run.sh --role requester --lcores 2,4,6,8,10,12,14,16 --doca-mode none --musq-group 0 --traffic esp --esp-encap hw --src-ips 1.1.1.1 --frame-size 162 --dst-ip 2.2.2.2 --sport 1025-1040 --dport 12345 --rx-steer rss --devargs mprq_en=1,rxqs_min_mprq=1 --rxd 8192 --rx-burst 512 --tx-burst 512 --warmup 1 --duration 7 --rps <rate / 8> (+ --service-time fixed:1000 for 1 us)
   ```

2. **Schedule** (`harness/pool8.py plan --blocks E`): smoke 2 runs (NAT at 16 Mpps, 1 us at 4), two searches of
   about 7 runs, 2 counter runs at each of the two maxima and 2 at the no-work maximum of 41: about 22 runs, 6 min.
3. **Verdict.** As E.
4. **Checks first.** Preflight (19:26, read only): both hosts ready, no `musq-testapp` on either, no VF, nothing of
   michlpd, nobody logged in. Smoke, stopping at the first failure: lossless and in order; all 8 cores receive
   within 1 %; NAT translates without misses; the work is 1 us within 3 %; the PMD reads the SN and places by it
   with no late, foreign or rebased packet; the DUT log shows 8 x 16,383 (checked in every run).
5. **Outputs.** As G and H; rows added to `runs.csv` and `points.csv`, `raw/`, `smoke-E.out`, `run-E.out`.
6. **Deviations, and what each outcome would mean.**
   - a. No sampled (profile) runs.
   - b. The NAT search starts at 41 with 0.5 Mpps resolution, as sw-sq 1x8's did; finding 74's mu_sq search started
     at 34 with 0.25.
   - c. The no-work bar is not measured again: it stays block D's 41 and only gets its two counter runs.
   - d. Build o3sn with the plain loop, as finding 74, not the template's o3.
   - e. Finding 74's ladders for mu_sq 1x8 (up to 24 Mpps) are not repeated with the small pools.
   - **Reading:** NAT near 41: the pools held it there too and mu_sq 1x8 equals sw-sq 1x8 in both groups. NAT
     clearly lower: something else limits 8 lanes through NAT, and the failing check says what. 1 us is expected at
     7.4 (the cores limit); a change would mean the pools cost the cores too.

## Agreed and done during the run (block E)

- **The go.** The user, 19:33: "go", on this card.
- **Smoke: 2 of 2** (19:34): both lossless and in order, all 8 cores receiving, pools 8 x 16,383; SQ numbers at
  0x4bbf.
- **The run: 19:35-19:39,** 18 runs (20 with the smoke; the card estimated 22): two searches of 6 runs, two
  counter runs at each of the two maxima and two at the no-work maximum of 41. No stop, no rerun, no firmware
  reset; MSR 0x1A4 restored; nothing left running on either host.
- **Order:** 0 of the 20 runs had a response out of order. **Pools:** 8 x 16,383 in every DUT log.
- **Deviations:** none during the run. All 6 counter runs were lossless.
- **Result:** through NAT 41.5 Mpps (41 and two more at 41.5 passed, 42 and 43 failed on TX+LATE; the cores 66 %
  busy), finding 74's first run 34, sw-sq 1x8 41. With 1 us of work 7.40 (7.5, 7.6 and 7.8 failed on RX; the full
  cores forwarded 7.447-7.466 Mpps), finding 74's first run 7.40 and 7.449-7.467.
- **Outcome, in the card's terms:** NAT near 41: the pools held it there too, and mu_sq 1x8 is within one step of
  sw-sq 1x8 in both groups. 1 us unchanged: the pools do not cost the cores.
- **After the run:** `analyze_lanes.py` / `build_xlsx_lanes.py` of finding 74 take the three points of this case;
  that workbook and plot rebuilt; `build_xlsx_pool8.py` shows block E in its Summary sheet.
