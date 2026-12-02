# Action items: finishing mu_sq and writing the paper

Written 2026-11-24. This list replaces [work-plan-2026-11.md](work-plan-2026-11.md), whose testbed nights never
ran (the testbed went to the elastic layout, findings 49-59). The findings are in
[musq-investigation.md](musq-investigation.md). Keep the Status column current: `open`, `started`, `done <date>`,
or `waits for <item>`. The page version is built from this file by `scripts/action_items_page.py`.

## The frame (decided 2026-11-24)

| Question | Decision | What it means for the list |
|---|---|---|
| Venue and deadline | NSDI '28, spring deadline (decided 2026-11-24, second answer) | Expected in late April 2027; the call is not out yet. Fallbacks: EuroSys 2028 spring, CoNEXT June ([paper/venues.md](paper/venues.md)). |
| The paper's contribution | mu_sq, the NIC feature | sw-sq, the distributor and RSS are baselines. The elastic layout is a short section, so its open items are optional. |
| Who writes | The author writes the text (decided 2026-11-24, second answer; it replaces "Claude drafts everything") | Claude prepares the outline, a fact sheet per section, the figures and tables, and reviews the drafts. NSDI does not accept a paper produced substantively by generative AI. |
| End of testbed work | No end date | Ordered by priority, not by date. |
| The paper's build | The latest build, with all the new features (decided 2026-11-25) | prom-dpdk branch `elastic-layout` (da25c743db, the same source as the private copy `dpdk-eval/src-elastic`, variant `MUSQ_BUILD=o3el`) and this repository's latest commit: core join, migration, RSS fallback, the policy, recovery (R1, guard, idle pad), the SN in the MAC, finding 46's fix. Every number in the paper comes from it (B9). |

## Where things stand

- **Evidence.** 59 findings are written (34 was written up on 2026-11-24, see B3; 48 is reserved for the lock
  campaign).
  Throughput against work, the NAT and LB tables, frame size and the first lock-stress round are complete sweeps.
  Latency, core scaling, repeatability, head-of-line blocking and drop recovery exist only as a few points.
- **The paper.** Target NSDI '28 spring. The outline is drafted ([paper/outline.md](paper/outline.md)); the author writes
  the text from it. The design of mu_sq is spread over the README, prom-dpdk's `NOTES.md` and `MUSQ_TEST_RESULTS.md`,
  and the findings. How the firmware serves a shared SQ is written down nowhere.

**Three risks to the chosen story, in the data we already have.** The list is ordered to settle them first.

1. **"Why hardware" is not shown yet.** The best distributor equals mu_sq where the cores limit (finding 20). The
   software ring equals it and is ahead at 8 lanes, with no latency tail (finding 45). M3 tests the software ring
   where it should be weak; decision U4 follows it.
2. **Real traffic reorders without loss.** On the trace the shared rings reorder 2-6 % of packets within flows,
   RSS none (findings 36, 41-43). The likely cause was measured once, without the decap: an SA whose outer
   destination varies per packet reaches the DUT already out of order, 1.8 % at 40 Mpps on RSS cores and 6.3 % on
   mu_sq lanes, and placement by fill count passes a swap inside a lane on (finding 34). All of those runs had
   recovery off; whether placement by SN repairs it is untested. M7.
3. **RSS on the inner flows can beat a ring.** Behind the NIC's decap, one SA of 256 connections carries 55 Mpps
   over RSS and 43-44 on its ring (finding 58). The paper has to say when mu_sq wins (few heavy inner flows) and
   show that baseline. M4.

## How to read the list

- **Priority** is judged against the chosen story. *Must*: the paper cannot be submitted without it. *Should*:
  answers a question a reviewer is likely to ask. *Optional*: future work unless it comes cheap.
- **Effort**: d = a day of work, n = a testbed night. All are estimates.
- **Every hardware item** goes through [test-request-template.md](test-request-template.md) (sections A-H, run
  card) and starts only on the owner's "go", as CLAUDE.md requires.
- Old work-plan rows are in brackets, for example [3.2].

## The paper's claims and what each still lacks

| # | Claim | Evidence in hand (findings) | Missing |
|---|---|---|---|
| 1 | RSS confines a heavy flow (one IPsec SA) to one core | 38-40 (one flow: RSS 17 Mpps), 36, 41 | every baseline at equal cores and on its best setting, including RSS on inner flows behind the NIC's decap and the distributor with one flow (M4) |
| 2 | mu_sq spreads one flow over N cores and keeps its order, with no ordering step in software | 9, 24, 38-39 (28 and 42 Mpps), 18, 27-30 | order on real traffic (M7); order at SN level behind the decap, in standard metrics (M8) |
| 3 | It costs less than ordering in software | distributor 17-21; sw-sq 31-35, 45-46 | the software ring under a stalled lock holder (M3), then U4; cost split (S2); its best lock (S3) |
| 4 | It scales with lanes and rings, up to stated limits | 15-16, 22, 25, 30 | one uniform scaling sweep (M4); a plain SQ like for like and the 8-lane loss (M10) |
| 5 | Latency is no worse | spot loads only | latency against load (M5) |
| 6 | It survives loss, overload and uneven work | 35, 47, 47b, 50 | the drop-recovery campaign (M9); head-of-line blocking (M6) |
| 7 | It holds for network functions and real traffic | 42-44 | the trace again (M7); an NF that writes per-flow state (S5) |
| 8 | The layout adapts at run time (short section) | 51-60 | nothing must: M12 done 2026-11-25 (finding 60) |
| 9 | Limits, stated plainly | 1-packet slots, one SA per group, ESP SN needed, one testbed | text (W8); multi-packet slots would lift the main limit (X1) |

## U. The owner's: decisions and people

| ID | Item | When | Status |
|---|---|---|---|
| U1 | People, started now because they take longest: who the authors are; NVIDIA's approval to publish; what may be said about the firmware; a description of how the firmware serves a shared SQ; the report of the firmware assert at SQN 0x8000 (finding 27); whether the PMD fork and the test app may be released | now | open |
| U2 | `/homes/ofekdg/dpdk-eval/src-lock` (the lock variants) exists in one copy and is not in git: allow it into prom-dpdk as a branch, as `elastic-layout` was | now | open |
| U3 | Sign off the outline, the claims and the names ([paper/outline.md](paper/outline.md)) | now | open |
| U4 | Gate on claim 3: after M3, word "cheaper than software" from what the data shows, or widen the story to the ordered shared ring in hardware and software | after M3 | open |
| U5 | Venue and who writes | - | done 2026-11-24: NSDI '28 spring; the author writes the text, Claude prepares and reviews |
| U6 | One source for all paper builds | before B9 | done 2026-11-25: the latest build, prom-dpdk `elastic-layout`; it contains `prom-main`, so no merge is needed for the paper. Still to do at B9: tag it, and rebase the lock variants onto it (U2, M3) |
| U7 | Core counting in the paper: the project's rule counts the distributor's workers only; a reviewer will ask for the total. Recommended: show both | in C3 | open |
| U8 | Multi-packet slots (X1): attempt, or leave as future work | after M10 | open |
| U9 | Other repository ends: the uncommitted `examples/l3fwd` and `tools/` in prom-dpdk's main checkout (commit or drop); musq-testapp `requester-throughput` into `main`; where the paper source lives (no TeX on danger51) | any time; the last before W1 | open |
| U10 | "go" for each test request | per test | standing |

## B. Housekeeping and documents (no hardware)

| ID | Item | Pri | Effort | Needs | Status |
|---|---|---|---|---|---|
| B1 | This list in the repository with a status column; a status per row in [work-plan-2026-11.md](work-plan-2026-11.md); the memory handoff | must | 0.25 d | - | done 2026-11-24 |
| B2 | [musq-investigation.md](musq-investigation.md): replace the stale "Where things stand (2026-10-08)", "Next steps" and "Tools added" with today's state | must | 0.25 d | - | done 2026-11-24 |
| B3 | Write up finding 34 from `docs/results/nf-transit-2026-11-05/` (the only distributor runs through NAT) | must | 0.25 d | - | done 2026-11-24 |
| B4 | README rows for the 17 options that have none | should | 0.25 d | - | done 2026-11-24 |
| B5 | [drop-recovery-design.md](drop-recovery-design.md) up to today: guard, idle pad, MAC carrier, the align step; the PMD hole timeout and R3 marked as not built, R1-W as waiting for M9 | must | 0.25 d | - | done 2026-11-24 |
| B6 | `docs/results/lock-stress-2026-11-21/README.md`: what is built, what never ran | should | 0.1 d | - | done 2026-11-24 |
| B7 | `docs/elastic-design.md`: the protocols of stages S1-S4 (the write-up half of old S5) | must | 1 d | - | open |
| B8 | `docs/musq-design.md`: one description of mu_sq itself (ring, slots, lanes, steering, the ordering argument, completions and doorbells, groups, recovery, limits) | must | 1.5 d | U1 for the firmware part | open |
| B9 | Build freeze [P0] on the latest build: tag prom-dpdk `elastic-layout` (da25c743db) and this repository's commit; build from them every variant the tests need: `o3el-ppw1` (exists, 1-packet slots), `o3el` (32-packet, for RSS and the distributor on multi-packet WQEs in M4; not built yet), the lock variants rebased onto the elastic source (M3, S3); sync and rebuild danger50; `docs/builds.md` records tags, library digests, firmware and host state; every harness runs with `MUSQ_BUILD=o3el` and checks the digest in its preflight. The older installs (`install-o2-nometa*`, `prom-o3*`) carry no paper numbers | must | 0.5 d + 0.5 d for the lock rebase | U2, the owner's OK (tags in prom-dpdk) | open |

## C. Paper framing (Claude drafts, the owner decides)

| ID | Item | Pri | Effort | Needs | Status |
|---|---|---|---|---|---|
| C1 | Outline and claims: thesis, contributions, claim-to-evidence map, list of figures and tables, the questions a reviewer will ask; one glossary (mu_sq / MUSQ / PROM; lane, ring, group, slot) with the anonymous form of each name. Then the outline down to paragraphs, each with the facts it rests on and their sources | must | 1 d + 1.5 d | - | drafted 2026-11-24: [paper/outline.md](paper/outline.md) and the paragraph outline [paper/sections.md](paper/sections.md); waits for U3 |
| C2 | Venue shortlist: candidates with their 2027 deadlines, page limits, anonymity and artifact rules and their policy on AI-drafted text; looked up, not from memory | must | 0.25 d | - | done 2026-11-24: [paper/venues.md](paper/venues.md) |
| C3 | Measurement rules, as a draft before M1 and final after M2: **(a)** the configuration of record (is the paper's mu_sq the one with recovery, guard and idle pad on? the headline sweeps ran without); **(b)** one verdict (strict, steady window, NIC discards counted); **(c)** equal cores and how they are counted (U7); **(d)** wire size stated (ESP adds 34 B); **(e)** generator-bound points marked "≥"; **(f)** the same settings for throughput and latency, or both shown; **(g)** 5 runs for every headline point. (a) is decided (2026-11-25, see the note below the table). Then judge the raw data of findings 18-21 and 27-44 again under it, offline, including the machine-check stalls of finding 53 (`comb.py`), and list which sweeps stand and which need a rerun | must | 1.5 d | M2 for the final pass | started 2026-11-25: draft [paper/method.md](paper/method.md); offline re-judge done ([paper/rejudge](paper/rejudge/README.md)); final after M2 |
| C4 | Related work: reading list, reference file, comparison table. Starting points: shRing, RSS++, packet spraying, software ordering (DPDK distributor, reorder library, eventdev), ordered scheduling in hardware, per-CPU IPsec SAs. Every source read, none cited from memory | must | 1.5 d | - | open |

**Configuration of record (decided 2026-11-25).** In every test, mu_sq and sw-sq run in the elastic loop
(`--elastic`) with recovery on (`--sn-recovery on`, the overload guard, the idle pad), on the paper's build. RSS and
the distributor run on the same build in their own loops. Measured costs: the elastic loop at most 2.6 cycles a
packet (F51), placement by SN 4.4-4.7 % where the cores limit (F47), guard and pad nothing where they are not needed
(F47b). What follows from the configuration checks (`src/config.cpp`):
- 1 packet a slot and the DOCA steering (`--doca-mode esp_rr`) for every ring case; the 32-packet build only for RSS
  and the distributor.
- sw-sq means stride placement: claims mode has no fixed positions and runs only as a control, without recovery.
- behind the NIC's decryption the SN comes from the destination MAC (`--sn-source mac`, about 9-10 cycles a
  packet, F56, F57); the NF tables of findings 37-43 ran without it.
- a ring fed by two SAs (the 3-flow column, 2:1) places by fill count, best effort (F52): say so in the table.
- not available for the rings: `--tx-lanes`, several RX queues a lane, `--plain-lcores`.
- the old sweeps ran in the plain loop without recovery: M1 measures both on the paper's build.

## M. Measurements: must

| ID | Item [old row] | Effort | Needs | Status |
|---|---|---|---|---|
| M1 | Anchor check on the latest build: about 8 points of the old sweeps (findings 15-46 all ran on older PMDs), with recovery off and on; equal within a step, or that sweep joins C3's rerun list | 0.5 n | B9 | open |
| M2 | Start of traffic: the losses of the first second that set strict maxima by chance (findings 24-35, 51). A ramped start (`--rps-steps`) and a deeper RX ring against today's step start; settles the strict rule | 0.5 n | B9 | open |
| M3 | The software ring where it should be weak [2.1, 2.2]: lock hold and wait times, a lock holder stalled inside and outside the lock, mu_sq under the same stalls. Preparation: rebuild the stale `o3lk*` app variants, add the missing stats and stall builds, `lockstress2.py`. Finding 48. Leads to U4 | 1 d + 1 n | B9 | open |
| M4 | Scaling and baselines at equal cores [3.3]: 1, 2, 4, 8 (16) cores at 0 and 100 ns, with many flows and with one heavy flow. Cases: RSS; RSS on inner flows behind the NIC's decap; the best distributor (also its one-flow column through NAT); sw-sq stride; mu_sq. RSS and the distributor also on multi-packet WQEs, their best PMD setting (every case ran at one packet a WQE so far; a plain SQ carries 62 Mpps against 43, finding 22). One large-frame column with work | 2 n | M2 | open |
| M5 | Latency against load [3.1]: p50, p99, p99.9, max (the requester reports them); RSS2, MUSQ2x2, SWSQ2x2, best distributor; 2x2 and 2x4; 0 and 100 ns; through NAT; at the throughput settings, from low load up, and with on/off bursts | 1 n | M2 | open |
| M6 | Head-of-line blocking [3.4]: `--work bimodal:` and `exp:` (both exist), one slow lane | 1 n | M4 | open |
| M7 | Real traffic [3.7]: the trace maxima of findings 41-43 with NIC discards in the verdict (done offline 2026-11-25: finding 43 drops a step, 48 → 44 and 40 → 36; 41 and 42 unchanged), on the paper's build; order with recovery on and the MAC carrier, with each lane's arrival order recorded (finding 34 measured it without the decap: is it the cause of the 2-6 %, does placement by SN repair it, and which NIC loses the order); why a lane carries more than an RSS core on the trace (finding 43, the 2.4 × rests on it). The trace rebuild takes 4 h after a reboot | 0.5 d + 1 n | B9 | open |
| M8 | Order evidence [3.10]: a check at SN level behind the decap (one observer per SA, so up to about 15 Mpps a SA) and the RFC 4737 / 5236 metrics, for the cases of findings 37-40 where order was never measured | 1 d + 0.5 n | B9 | open |
| M9 | Drop-recovery campaign [1.7, 1.8]: loss rate 1e-6 to 1e-2 × pattern (single, burst, one lane) × layout (1x2, 2x2, 2x4) × engine (mu_sq, stride; RSS and claims as controls) × recovery (off, R1, R1 + guard + idle pad, and the align step after a trip); overload above the strict maximum; a subset behind the NIC decap with the MAC carrier; one run past the 2^32 SN wrap. Its late-SN counts decide R1-W | 1 d + 2-3 n | M7 | open |
| M10 | Ring limits, must part: a plain SQ like for like with a mu_sq ring (same frame, ESP, SEND against eMPW); the 8-lane loss (mu_sq 34 against sw-sq 41.5 Mpps, finding 45) at `--txd` 8192 and 16384 | 0.5 n | B9 | open |
| M11 | Repeats [3.2]: the headline numbers that still come from old sweeps, 5 times each, a fresh DUT per run, a firmware reset mid-night (new campaigns carry their own repeats, C3g) | 1 n | M4-M10 | open |
| M12 | Run-time adaptation (§7) on the paper's build [decided a must 2026-11-25]: the scenarios of finding 58 (core join, core join under overload, migration, RSS fallback with either gate) and of finding 59 (the policy: pcj, pcjl, pmig, prss, pcalm), 5 runs each, mu_sq and sw-sq; plus three scripted directions never tested under changing traffic: cores leaving under load, a flow moving back to its first ring, a move into a group that is already loaded. New scenarios only: the harnesses are `elastic-dyn-2026-11-24/harness/dyn.py` and `elastic-policy-2026-11-24/harness/pol.py`. About 120 runs, one responder start each: the firmware's SQ-number budget (about 220 starts a boot) needs the gated firmware reset | 0.5 d + 1 n | B9 | done 2026-11-25 (finding 60; on the installed build, identical to elastic-layout da25c743db, before B9's tag) |

## S. Should

| ID | Item [old row] | Effort | Needs | Status |
|---|---|---|---|---|
| S1 | The distributor (`--dist-self`) through the rest of the NAT and LB tables [3.5] | 0.5 d + 1 n | B3, B9 | open |
| S2 | Cost split [3.6]: cycles a packet into claim, publish, doorbell and completion; doorbells and PCIe bytes a packet; RSS, mu_sq, sw-sq | 0.5 d + 0.5 n | M3 | open |
| S3 | The best software lock [2.6, 2.9] (TTAS, waiter flag, ticket, lock-free: built, never run; the lock-free variant needs a smoke with a firmware reset at hand) and eight queues across two NUMA nodes [2.3] | 1 n | M3 | open |
| S4 | Ring limits, the rest: a TX-only ceiling; ring 1 receiving only (what rings share, finding 26) | 0.5 n | M10 | open |
| S5 | An NF that writes per-flow state from several cores (`stats` or `billing`: implemented, never measured) | 0.5 n | B9 | open |
| S6 | RSS++: rerun the skewed-flows comparison on today's testbed (old harness in `/homes/ofekdg/prom_test_trex_mk`), or cite only; decided in C1 | 0.5 d + 0.5 n | C1 | open |

## X. Optional and stretch

| ID | Item | Effort | Status |
|---|---|---|---|
| X1 | Multi-packet slots (2 and 4 packets) with SN-indexed placement: would lift the one-ring, one-SA limit above 43 Mpps. The largest possible gain for the paper, and new development | 3-4 d + 1 n | waits for U8 |
| X2 | Rest of lock stress [2.4, 2.5, 2.7, 2.8]: 1x16, small and synchronised bursts, soak, completion contention | 2.5 n | open |
| X3 | Energy: Mpps per watt [3.8] | 1 n | open |
| X4 | Elastic layout: the policy's undo and back-off on hardware (needs an elephant-connection option in the requester), flow churn [3.9], shrink policy, anticipation, the RSS-mode maximum, a cap on the strict gate's hold, RSS over fewer cores | 0.5-2 d each | open |
| X5 | Diagnostic counters: "SN gap slots" one too high, "SN skip short" undercount | 0.25 d | open |
| X6 | Never measured: the app's `--shared-txq` at saturation, sw-sq claims behind an NF | 0.5 n | open |
| X7 | Why a tripped mu_sq ring forwards 6 % less than with recovery off (finding 47b) | 0.5 n | open |

## W. Writing (the author writes; Claude prepares and reviews)

Decided 2026-11-24. The author writes every sentence of the paper. Claude's part is material to write from and
checks on what was written: outlines and fact sheets as notes (claims with their numbers and sources, never
sentences to copy), figures and tables, reviews against the evidence, and language edits on the author's own text
when asked. NSDI's call allows AI tools "for improving the grammar and clarity of human-written text" and asks the
authors to attest that the text is primarily theirs.

| ID | Item | Who | Effort (Claude) | Needs | Status |
|---|---|---|---|---|---|
| W1 | Skeleton: the USENIX template with the paper's sections, every number a macro generated from the figures workbook, so text and figures cannot disagree | Claude sets it up; the author writes in it | 0.5 d | C1, U9 | open |
| W2 | Figures: one script per figure (matplotlib to PDF, one style, a unique marker per line) and `docs/results/paper-figures.xlsx` [3.11]; a provenance line per figure (campaign, build tag, firmware, host state). The diagrams that need no hardware come first: the ring and its lanes, the ordering argument, how a loss shifts the order and how recovery heals it. The author decides what each figure shows | Claude | 1 d + 0.25 d a figure | C1 | open |
| W3 | Design and implementation (§3, §5): fact sheet from B8; the text | Claude: fact sheet; the author: text | 0.5 d | B8 | open |
| W4 | Evaluation method (§6.1): fact sheet from C3; the text | Claude: fact sheet; the author: text | 0.25 d | C3 | open |
| W5 | Evaluation subsections: a fact sheet for each when its data is final; the text | Claude: fact sheets; the author: text | 1.5 d | M1-M11 | open |
| W6 | Run-time adaptation (§7): fact sheet from B7; the text | Claude: fact sheet; the author: text | 0.25 d | B7 | open |
| W7 | Background, motivation and related work (§2, §9): reading notes and the comparison table from C4; the text | Claude: notes; the author: text | 0.5 d | C4 | open |
| W8 | Discussion and limits (§8), then introduction, abstract and conclusion: the list of limits and threats to validity; the text, last | Claude: list; the author: text | 0.25 d | W3-W7 | open |
| W9 | Reviews of each draft: every number traced to its source, claims against the findings, missing baselines, clarity; then a reading as three reviewers; then the people of U1 | Claude, then the author's co-authors | 0.5 d a round | a draft | open |
| W10 | Submission: the USENIX template, 12 pages plus references and appendices, anonymity (names in the text, the repositories and the PMD), the attestation that the text is the authors', disclosure that the code was written with a coding assistant, number audit (every number traced to a workbook cell). Artifact: hard-coded hosts and paths out of the harnesses, what runs without the firmware, the trace archived with a checksum and its terms of use checked | Claude prepares; the author submits | 1.5 d | the NSDI '28 call | open |

## Order

Target: the NSDI '28 spring deadline, expected in late April 2027 (check the call when it is out). Working back
from it: the must nights done by early March, a full draft by early April, one review round before the deadline.

1. **Now:** U1 and U2 (people and the unprotected copy), U3 (the outline). In parallel, no hardware: B1-B6, C1, C2, C3 draft. They
   lead to U3, U5, U6, U7.
2. **Freeze, then the nights that can change the story:** B9, M1, M2, **M3** (then U4), **M7**, **M4**.
3. **The rest of the must nights:** M8, M5, M6, M10 (then U8), M9, M12, M11. Between nights: C3 final, B7, B8, C4, W1-W4.
4. **Should items as the outline needs them:** S2, S3, S5 first, then S1, S4, S6.
5. **W3-W8 as the data lands:** a fact sheet first, then the author's text; W9 for every draft; W10 for NSDI '28 spring.

**Totals (estimates):** must 12-13 nights and about 4.5 d of preparation; should 3-3.5 nights and about 1.5 d;
documents and framing about 8.5 d; on Claude's side, outlines, fact sheets, figures and reviews about 6 d plus 0.5 d a review
round; the text is the author's.

## Standing risks

- The hosts are shared: another user's VF and pause frames are checked before every run.
- The firmware asserts after about 220 DUT starts per boot: the harness's SQN guard and the gated firmware reset.
- A reboot loses the host setup (hugepages, pause frames, the machine-check poll) and costs 4 h of trace rebuild.
- danger51 has about 4 GB of free disk: raw data is kept small.
- No spare nights are booked: count one spare for every four planned.
- The lock-free software variant can send doorbell writes out of order; the firmware's reaction is unknown, so
  its first smoke (S3) runs with a firmware reset at hand.

## Old work-plan rows: where each went

| Old row | State on 2026-11-24 | Now |
|---|---|---|
| P0 build freeze | not started; only `prom-o3-ppw1` has finding 46's fix | B9 |
| 1.1 drop taxonomy | done ([drop-recovery-design.md](drop-recovery-design.md) §2) | - |
| 1.2 recovery design | done 2026-11-21 | - |
| 1.3 SN behind the NIC decap | done: metadata (finding 50), strip by the lane (55), destination MAC adopted (56) | - |
| 1.4 silent loss injector | done (`--test-rx-loss`, `--test-stall-us`) | - |
| 1.5 R1 and burst with holes | R1 and the overload guard done in the app (findings 47, 47b); burst with holes (R3) not built | left open |
| 1.6 R2 hole timeout | done in another form: the app's idle pad (finding 47b); no timeout in the PMD | left open |
| 1.7 drop-recovery campaign | not started | M9 |
| 1.8 write-up | findings 47 and 47b written; no campaign directory | M9 |
| 2.0 pick candidates | done 2026-11-21: all kept | - |
| 2.1 lock instrumentation | built (`o3lk0s`), never run | M3 |
| 2.2 lock holder stalls | stall knob built (`o3lk0t`), never run | M3 |
| 2.3 lanes across NUMA nodes | not started | S3 |
| 2.4 16 queues per lock | not started | X2 |
| 2.5 smallest and synchronised bursts | `--tx-on-off` built, never run | X2; on/off bursts also in M5 |
| 2.6 lock design A/B | four variants built and model-tested, never run | S3 |
| 2.7 soak | not started | X2 |
| 2.8 completion contention | not started | X2 |
| 2.9 lock campaign, finding 48 | not started | M3, S3 |
| 3.1 latency against load | not started | M5 |
| 3.2 repeatability | not started | M11, C3 (g) |
| 3.3 core scaling | not started | M4 |
| 3.4 head-of-line blocking | not started | M6 |
| 3.5 distributor in the NF tables | not started; finding 34 holds the only runs (2 SAs, NAT) | B3, M4, S1 |
| 3.6 cost breakdown | not started | S2 |
| 3.7 correction reruns | not started | M7 |
| 3.8 energy | not started | X3 |
| 3.9 dynamics | flows joining mid-run done (findings 58, 59); flow churn not | M12, X4 |
| 3.10 standard reorder metrics | not started | M8 |
| 3.11 findings and paper figures | not started; 49-59 went to the elastic layout, so new findings start at 60 (48 stays the lock campaign's) | W2 |
| S1 spare nights | none used | Standing risks |
| S2 review and handoff | - | this list |
| Elastic plan, stage S5 | not started | B7 (write-up), M12 (campaign), X4 |

Decision points of the old plan: M1, M2 and the 1.3 go/no-go are settled (2026-11-21, 2026-11-23). G1 becomes the
go for M9, G2 the go for M3. M4-M6 are replaced by this list.

## Open points of the findings: where each went

The numbers in brackets are findings. "Left open" means no action is planned; the paper states the ones that bear
on a claim (W8).

**The NIC and the ring**

| # | Open point | Now |
|---|---|---|
| 1 | What sets a send queue's ~43 M WQE/s (13, 22) | M10, S4 |
| 2 | Why one RX queue stops at 35 Mpps with its core at 90 % (22) | left open; stated as a limit |
| 3 | The 2.6 % between mu_sq and one plain SQ mixes UDP against ESP and SEND against eMPW (22) | M10 |
| 4 | What the rings share: ring 1 costs ring 0 (25, 26, 54) | S4 |
| 5 | Why a ring carries less as its cores get busier (30) | left open |
| 6 | 8-lane rings: the descriptors or the lanes (16, 30, 33, 45, 51) | M10 |
| 7 | What 8 lanes buy with per-packet work (51) | M4 |
| 8 | About 1 Mpps refused between 37 and 39 Mpps offered (14) | left open |
| 9 | The standing skew of 1.2-1.9 K slots (6) | left open |
| 10 | 3 of 30 fresh starts stay in the full-ring regime (10) | left open |
| 11 | The completion probe misses the real completion point (10) | left open |
| 12 | SEND WQEs in 1-packet slots: built, result never recorded | M10 |
| 13 | The diagnostic doorbell lock and the same-load layout tests: never done | left open |
| 14 | `prev_drain` reset and epoch padding, only for 32-packet slots (3, 4) | left open; X1 would reopen it |
| 15 | The firmware assert at SQN 0x8000 (27) | U1 |

**Cost per packet**

| # | Open point | Now |
|---|---|---|
| 16 | Where mu_sq's +20 and sw-sq's +24 cycles a packet go (28, 32) | S2 |
| 17 | Stride's cost is not stable: 0.86 of mu_sq through NAT, 0.92-0.94 without (37, 38, 43) | S2 |
| 18 | Why a mu_sq lane carries more than an RSS core on the trace (43) | M7 |
| 19 | The split of the strip's cost (55) and of the MAC carrier's 9 cycles (56) | left open |
| 20 | An RSS-mode core is busier than a lane at the same rate (57) | left open |
| 21 | A 21-25 µs latency maximum in every `swsq4x2s` run (45) | M5 |
| 22 | Cheaper forms of the doorbell re-check (46) | S3 |
| 23 | What each change gave of the 112 to 78 cycles a packet (29) | left open |

**Start of traffic, stalls, generator limits**

| # | Open point | Now |
|---|---|---|
| 24 | Stalls and losses at the start of traffic in every layout (24, 27, 28, 32, 35, 51) | M2 |
| 25 | A one-off loss of 235 K packets in the first second after a rebuild (54) | left open; M2 watches for it |
| 26 | RSS2's maximum at 256 B is bound by the generator (29, 44) | left open; marked "≥" |
| 27 | The shared rings' limit on real traffic is bound by the generator, ≥ 64 Mpps (41, 42) | M7; marked "≥" |
| 28 | RSS on 4 cores through NAT; the plain queues' TX ceiling in DOCA mode (1, 37) | M4 |
| 29 | The RSS-mode maximum; RSS over fewer of a group's cores (57, 58) | M4 for inner RSS at equal cores; X4 |

**Measuring order**

| # | Open point | Now |
|---|---|---|
| 30 | Order was not measured in the synthetic NAT tests (37-40) | M8 |
| 31 | The cause of reordering within flows without loss; each lane's arrival order (34, 36) | M7 |
| 32 | No check at SN level behind the decap (58) | M8 |
| 33 | The order check at 50 Mpps saw 40 % of the responses (57) | M8; stated in W8 |
| 34 | The trace maxima of findings 41-43 may be a step high (44) | done offline 2026-11-25: finding 43 lower by a step, 41 and 42 unchanged |
| 35 | Finding 44's 64-128 B points are 10 % below earlier runs (44) | M1, C3 |

**Drop recovery**

| # | Open point | Now |
|---|---|---|
| 36 | A tripped mu_sq ring forwards 6 % less than with recovery off (47b) | X7 |
| 37 | Stride after a trip is limited by its cores (47b) | M9 |
| 38 | Bringing the lanes into step after a trip: a restart, or the elastic align step; the policy's undo only in the model (47b, 52, 59) | M9, X4 |
| 39 | Counters: "SN skip short" misses up to 1.7 %, "SN gap slots" can end one high (47, 56) | X5 |
| 40 | Not built: the PMD hole timeout, burst with holes (R3), a cheaper refused skip, a cap on the skip run (36, 47) | left open |
| 41 | R1's maxima at 0 ns lie inside the noisy band; stride with R1 passed strict runs and collapsed on the ladder (47) | M1, M9 |

**Elastic layout**

| # | Open point | Now |
|---|---|---|
| 42 | The RX side of a core with several lanes; finding 49's 8-lane run with a small pool (49, 51) | X4 |
| 43 | The strict gate loses above ~30 Mpps a group; its hold cap; `--rxd 4096` costs an overloaded ring 14 % (52, 57, 58) | X4 |
| 44 | sw-sq met its criteria in 6 of 10 core-join runs (58) | X4 |
| 45 | The policy: no anticipation, no shrinking, undo and back-off never run on hardware (59) | X4 |
| 46 | A ring shared by two SAs is 21-70 % out of SN order (52) | stated in W8: strict order needs one SA a ring |

**Never run or never written**

| # | Open point | Now |
|---|---|---|
| 47 | Finding 34 (written 2026-11-24); the distributor in the NAT and LB tables | B3, M4, S1 |
| 48 | Finding 48, lock stress round 2 | M3, S3, X2 |
| 49 | The paper benchmarks 3.1-3.4 and 3.8-3.10 | M4, M5, M6, M8, M11, X3 |
| 50 | The app's `--shared-txq` at saturation (31) | X6 |
| 51 | sw-sq claims mode behind an NF | X6 |
| 52 | The l3fwd, stats and billing NFs | S5 for one that writes state; l3fwd left open |
| 53 | Distributor variants never built; the stock PMD's +4 % not used (19, 20) | left open; M4 runs the distributor on its best PMD setting |
| 54 | Lost raw data of findings 13 and 14 | left open: no figure may rest on them |

## Caveats that C3 and W8 carry into the paper

- Generator ceilings: about 50 Mpps with 4 SAs, 55 Mpps at 256 B, 65 Mpps on the trace, about 26 Mpps a source.
- The requester's receive side: one 5-tuple lands on one lcore at 15-16.5 M/s; `--rx-steer rss` spreads plain
  responses since finding 58.
- PCIe: from 1024 B every design is bound by the DUT's Gen4 x16 link (findings 16, 44).
- The verdict changed over time (0.01 % rule, strict whole run, steady window; NIC discards only from finding 44),
  and most points have 2-3 runs and no error bars.
- `--work` is quantised to 29 ns steps (finding 27).
- All ordered results use 1-packet slots, which run at the send queue's WQE rate.
- The mempool's size changes results (findings 33, 49, 51).
- Host state was not constant in October (`numa_balancing`, governor: findings 14, 17), and the machine-check
  poll hit 2-5 % of runs before 2026-11-23 (finding 53).
- Most RSS2 comparisons give the rings two or four times RSS's cores; ESP adds 34 B on the wire to the ring cases.
- One testbed: danger50/danger51, ConnectX-9, Xeon 4314 at 2.4 GHz, DOCA Flow 3.3.
