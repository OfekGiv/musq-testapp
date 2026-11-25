# Offline re-judge of the old sweeps (2026-11-25)

Action item C3 of [../../action-items.md](../../action-items.md): every run since 2026-10-31 judged again from its
per-second DUT log under two uniform verdicts, so the effect of the rule can be told from the effect of the
system. No hardware was used. Run: `taskset -c 1,3,5,7 python3 docs/paper/rejudge/rejudge_all.py` (20 s).

- **S (steady):** in the windows at ≥ 98 % of the top offered rate (first and last dropped), nothing refused at TX,
  nothing missed at RX, no NIC buffer discard; the generator reached 98 % of the target (else GEN).
- **W (whole run):** S, and nothing refused and at most 2 frames lost over the whole run, start of traffic included.
- A case's maximum = the highest target at which every run passes. The campaign's own `pass` column is aggregated
  the same way, so own against S or W shows the rule's effect alone (not the published numbers, which also follow
  each search's stopping rule).

Outputs: `runs.csv` (5,395 runs), `groups.csv` (555 cases). Like every CSV of this repository they are not in git
(`.gitignore`: `*.csv`); the script rebuilds them from the campaigns' raw logs on danger51.

## Check of the script

The script reproduces each campaign's own rule where the rules are the same: the whole-run campaigns (findings
27-35) agree with W on 2,531 of 2,535 runs; the steady campaigns of findings 37-40 and 44-46 agree with S on every
run.

## What changes

| Findings | Their rule | Under S | Under W |
|---|---|---|---|
| 15-21 (October: cores × frames, the distributor) | 0.01 % loss, saturation | no per-second logs: cannot be re-judged | - |
| 22, 24-26 | small steady refusals allowed | four maxima drop: `musq2` 41 → 38, `app_2rx_1wqe` 38 → 36 (F22); `rss2` 60 → 55, control `ctl_plain2q` 60 → 50 (F24-26) | 4 of 24 cases lower still (start-up loss) |
| 27-35 | whole run (W) | higher in 54 of 212 (F27-33), 10 of 16 (F34), 10 of 56 (F35) cases, by a median 0.5-1 Mpps, at most 23 % | = their own |
| 36 | steady, plus order and stranding | - | six cases with start-up loss, e.g. 2 lanes on the trace 22.8 → 18.7 |
| 37-42, 44-46 | steady (S) | = their own, except NIC discards in F41 and F42 (no maximum changes) | 1-4 cases each with start-up loss, e.g. RSS2 with 20 flows 36 → 28 (F40), RSS2 on the LB trace 36 → 28 (F42) |
| 43 | steady, NIC discards not counted | **the trace maxima drop a step: MUSQ2x2 48 → 44, SWSQ2x2 40 → 36** (finding 44's caveat, confirmed) | - |

Reading: the choice between S and W moves a maximum by up to about 20 %. Most of it is loss at the start of traffic
(finding 24's start-up refusals, finding 51's first-second losses). M2 measures whether a ramped start removes it.
