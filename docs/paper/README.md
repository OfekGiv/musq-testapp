# Paper material

What the paper is written from. The author writes the text; everything here is notes, figures and checks, not text
to copy. Decided on 2026-11-24, see [../action-items.md](../action-items.md) (frame, items C and W).

| File | Content |
|---|---|
| [outline.md](outline.md) | Thesis, contributions, sections and page budget, figures, reviewer questions, limits, related-work groups, names. Waits for the author's sign-off (U3). |
| [sections.md](sections.md) | The outline down to paragraphs: for each, the point it must make, its facts with their sources, and what is missing; a table of numbers that disagree between findings. |
| [method.md](method.md) | The measurement rules (C3): configuration of record (decided), verdict, cores, traffic, generator limits, repeats, order metrics, host and build; which old sweeps can stand. |
| [rejudge/](rejudge/README.md) | The offline re-judge of 5,395 old runs under one verdict, with its script and outputs. |
| [venues.md](venues.md) | The venue shortlist and the rules on AI-written text. Target: NSDI '28, spring deadline. |

## Working rules

- **The author writes every sentence.** Claude's notes state claims as short notes with their numbers and sources.
- **Every number has a source:** a finding in [../musq-investigation.md](../musq-investigation.md) with its line, or
  a cell of the figures workbook once it exists (W2). A number without a source does not go into the paper.
- **Language edits** only on text the author wrote, and only when asked.
- **Disclosure:** the PMD changes, the test application and the harnesses were written with a coding assistant. The
  submission says so where the venue asks for it (W10).
- **Names:** the internal names (mu_sq, PROM, the hosts, the repositories) identify the authors; the paper uses the
  names of the outline's glossary.
