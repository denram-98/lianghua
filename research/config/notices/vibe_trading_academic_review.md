# Vibe-Trading academic next-batch review

This review is intentionally separate from the computable external-factor
catalogue.  A reviewed file is not registered, admitted, or authorized for the
formal strategy.

## Fixed source

- Repository: https://github.com/HKUDS/Vibe-Trading
- Pinned commit: `c3b33d33836f02b8a1cadade992204b2236b15b4`
- Repository license: MIT
- Repository license blob:
  `08701c0ee954c73edbc0d64178641cadd7faf58a`
- Reviewed at: `2026-07-29`

## Ready for a future adaptation batch

### `academic_retskew`

- Path: `agent/src/factors/zoo/academic/retskew.py`
- Git blob: `cb8a25b477a8ab2ed4efc40870df61e28aba532f`
- Inputs: daily close
- Upstream expression: negative trailing 60-session sample skewness of daily
  simple returns, followed by a per-date cross-sectional z-score.
- Review result: formula and direction are sufficiently explicit for a local
  adapter and equivalence tests.

The first trusted Candidate Bench completed on 2026-08-01.  This factor was
then introduced as the isolated candidate
`external_academic_retskew@1.0.0`, with an independent local adapter,
formula-equivalence tests, and a retrospective hypothesis binding.  The
cross-sectional contract was later corrected to same-day PIT membership and
versioned as `external_academic_retskew@1.1.0`; v1.0 evidence is historical
only.  This review does not imply statistical admission or strategy
authorization.

## Blocked pending formula semantics review

### `academic_carhart_mom`

- Path: `agent/src/factors/zoo/academic/carhart_mom.py`
- Git blob: `4b0c583bc67197c74d7c6f746cafae1d4c15742e`
- Inputs: daily close
- Upstream expression:
  `return(close_t, close_t-252) - return(close_t, close_t-21)`.
- Claimed concept: canonical 12-month momentum excluding the most recent
  month.

The implemented expression is not algebraically equivalent to the canonical
skip-month return `close_t-21 / close_t-252 - 1`.  Therefore it must not be
introduced under a canonical Carhart label without an explicit choice:

1. reproduce the upstream expression and label it as a Vibe-Trading price
   proxy; or
2. implement the canonical academic formula as a separate definition with its
   own provenance and equivalence tests.

No choice has been made, so this candidate is blocked and absent from the
computable catalogue.
