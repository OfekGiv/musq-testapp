# Measurement rules for the paper (draft)

Action item C3 of [../action-items.md](../action-items.md), drafted 2026-11-25. Decided items are marked; the rest
are proposals for the owner, to be final after M2. They apply to every test of section M and S.

## (a) Configuration of record: decided 2026-11-25

- mu_sq and sw-sq (stride placement) run in the elastic loop with recovery on (`--elastic --sn-recovery on`,
  `--sn-guard-ms 10`, `--sn-idle-pad-us 300`), one packet a slot, on the paper's build (prom-dpdk `elastic-layout`,
  `MUSQ_BUILD=o3el`). Behind the NIC's decryption the SN comes from the destination MAC (`--sn-source mac`).
- RSS and the distributor run on the same build in their own loops; each also on its best PMD setting
  (multi-packet WQEs), from the 32-packet build.
- Measured costs of the configuration: elastic loop at most 2.6 cycles a packet (F51), placement by SN 4.4-4.7 %
  where the cores limit (F47), guard and pad nothing where not needed (F47b), the MAC carrier 9-10 cycles (F56, F57).

## (b) Verdict: proposal

- **The maximum is the highest offered rate at which every run passes the steady rule S:** in the windows at
  ≥ 98 % of the run's top offered rate (first and last window dropped), nothing refused at TX, nothing missed at RX
  and no NIC buffer discard. Requester-side checks (responses matched, order) are reported, not part of S.
- **Loss at the start of traffic is reported beside it** (packets refused or lost before the steady windows), never
  hidden.
- **If M2 shows that a ramped start removes the start-up loss, the rule becomes W** (nothing lost over the whole
  run), which is what "loss-free" means to a reader. Until M2: S.
- Why: the offline re-judge ([rejudge/README.md](rejudge/README.md)) shows the rules disagree by up to about 20 % on
  the same runs, and the findings used four different rules over time.

## (c) Cores: proposal, with decision U7

- The x-axis counts every core of the data path: lanes, RSS cores, distributor workers and the master. The main
  lcore (statistics) is left out for every design.
- The distributor is also shown counted by workers only (the project's rule since 2026-10-29), so both readings are
  on the page. Recommended in U7.

## (d) Traffic and frame size: proposal

- Every design gets the same traffic on the wire: ESP from the generator's NIC, one SA a source address; the frame
  size stated on the wire (ESP adds 34 B to the inner frame).
- RSS appears twice: on the outer SA (one SA a core, which keeps order) and on the inner flows behind the NIC's
  decryption. Plain UDP only as a reference, labelled.
- The work knob is reported as the measured spin (whole turns of about 29 ns, F27), not the requested value.

## (e) Generator limits: proposal

- A run whose offered rate stays below 98 % of its target while the DUT lost nothing is generator-bound: the point
  is reported as "≥ the offered rate".
- The generator's ceilings are stated with the testbed: about 50 Mpps with 4 SAs, 55 at 256 B, 65 on the trace; one
  5-tuple received at 15.3-16.5 M a second (F29, F41, F45, F38).

## (f) One setting for throughput and latency: proposal

- Latency is measured at the configuration of record, not at a setting tuned for it.
- **Open point:** `--db-wqes 128` (doorbell batching), used by the latest campaigns for mu_sq, buys about 1 Mpps of a
  ring's maximum (F13) and raises RTT p50 from 8-9 µs to 18-53 µs (F18). Proposal: off in the configuration of
  record; M5 shows both at a few loads.

## (g) Repeats: proposal

- Sweep points: 3 runs, all passing, at the maximum.
- Headline points (those in the abstract, the introduction and the figures' key comparisons): 5 independent
  searches, a fresh responder each; reported as the median with the range.
- The search step is stated with each table (0.25-0.5 Mpps).

## (h) Order: proposal

- "In order" means 0 out of SN order at the requester, at SN level. Where only the connection-level check is
  possible (behind the decryption, until M8), it is labelled as such.
- Reordering is reported in standard metrics: the reordered share and extent (RFC 4737) and n-reordering (RFC 5236),
  plus stranded packets.

## (i) Host and build: proposal

- Every night starts with the preflight of the host-state table (hugepages, pause frames off, machine-check poll
  off, governor, NUMA balancing, IRQ affinity), the other user's VF checked, and the build's library digest compared
  with `docs/builds.md` (B9).
- Every campaign records firmware version, build tag and host state in its README (provenance for W2).

## Which old sweeps can stand (from the re-judge)

- **Cannot stand without a rerun:** findings 15-21 (no per-second logs), and the distributor tables (they ran on an
  older build and a different rule). M4 reruns them.
- **Stand after a correction:** finding 43's trace maxima (44 and 36, corrected in the finding); findings 22 and
  24-26 under S (four maxima lower).
- **Depend on M2:** findings 27-35 (whole-run rule); under S 74 of their 284 cases would be higher.
- **Stand as they are under S:** findings 37-42, 44-46.
- **All of them** still pass through M1 (the anchor check on the paper's build and configuration), since none ran
  with the configuration of record.
