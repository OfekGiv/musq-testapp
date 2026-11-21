# 1024 flows (destinations) under one SA: stopped at the smoke (2026-11-14)

The plan was to send 1024 flows to RSS2, MUSQ2x4 and SWSQ2x4 through NAT:
- **Traffic:** one source, 1.1.1.3, sent to 1,024 destinations (`--dst-pop 1024 --dst-zipf 0 --dst-seed S`), with one
  NIC SA for all 8 requester lcores.
- **DUT:** a NAT table built for the same population.
- **Harness:** `harness/flows1024.py`. It picked seed 2 for the most even split (rss2 0.503, groups 0.496/0.504).

**Why it stopped.** The musq2x4 smoke at 3 Mpps stranded 15,392 packets at the end of the run, and the requester
matched 12,919 fewer responses than it sent. Every seed-search run of musq2x4 (`runs.csv`, block `probe`) did the
same, 10,632-15,392 packets each.
- The NIC's group hash takes the outer source and destination. So each group received a random half of the one SA's
  sequence numbers.
- mu_sq picks a lane by SN, so the 4 lanes of a group got uneven counts that drifted apart over the run.
- The ring sends its slots in order, so a lane that is ahead waits for the others. When traffic stops, its extra
  packets stay in the ring.
- In every run, the stranded count equals the sum over each group of (the busiest lane's packets − each lane's
  packets): 12,214 vs 12,948, 11,419 vs 11,422, 12,454 vs 12,459, 10,632 vs 10,635, and 15,392 vs 15,396.
- The imbalance grows with the number of packets, so at higher rates it would exceed the ring and turn into TX
  refusals.

The project's documented fix is `--group-hash src` on the DUT with one SA per group (README "Traffic", finding 34).
The test was not continued in this form. You chose real traffic split over 2 SAs instead
(`../trace2sa-nat-2026-11-14/`, finding 41).
