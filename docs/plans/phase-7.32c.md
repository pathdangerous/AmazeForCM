# Phase 7.32c: the cross-reference rule can be shown live

Goal: the demo can show `exists_in_feed` working. Most `SYN_EOD_Prices` rows name an instrument that exists in
`SYN_Bond_Reference`; a few do not. **No model call, no migration, no product code change.**

Branch `phase-7.32c` from `main` `5cc097c`.

## Tasks

**T1 Overlapping identifiers (`scripts/make_demo_data.py`).** `equities()` gives each equity the `isin` of bond
`i % N_BONDS` (`isin(COUNTRIES[j % 6][0], 500000 + j)`, the bonds' own formula), except every 20th (`i % 20 == 19`):
those 6 of 120 equities keep their own ISIN, which no bond has. It uses no random number, so every other value in both
feeds is unchanged. All prices variants share `equities()`, so every variant gets the same ISINs.
- Flagged by the `isin` reference rule: **6 of 120 rows (5.0%)**, under the back-test's "more than half" limit.
- Test: `tests/test_demo_data_scores.py`, unchanged, still 99.2 / 88.6 / 98.8 / 86.6. If one moves: stop, report the cause,
  change nothing to restore it.

**T2 The demo test shows it (`tests/test_demo_reference_rule.py`, rewritten).** Bonds onboarded and released; prices with the
bonds as a load dependency; the `isin_exists_in_syn_bond_reference` rule added by hand from the template and approved; a
prices load scored. Asserts 6 flagged rows and the trust score that follows (measured, then pinned).

**T3 Demo script.** The local `Claude outputs/Amaze-demo-script-v3.md` (git-ignored, like the zip) gets a short section after
Part 7, and `amaze-demo-data.zip` is rebuilt (the xlsx files, README and `make_demo_data.py`).

## Assumptions

1. The brief calls the new section "Part 8", but Part 8 already exists (governance and insight). It is added as **Part 7b**;
   nothing is renumbered. Reported as a deviation.
2. `isin` values repeat among the equities (120 equities, 80 bonds): the `isin` is not a key (the key is
   `INSTRUMENT_KEY`), and the reference table holds distinct values. If a score or a test shows this matters, stop and report.
3. The `instrument_id` rule stays 100% flagged (SYN-EQ vs SYN-BD) and is not part of the demo; "Change nothing else".
4. Only the rule on `isin` is demonstrated; the file `Claude outputs/` is not committed (git-ignored), so the commit holds
   the script, the test and the docs only.
