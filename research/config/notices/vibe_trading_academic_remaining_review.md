# Vibe-Trading remaining academic-factor review

This is a source and semantics review, not a computable-factor registry.
Nothing in this file is admitted or authorized for the formal strategy.

## Fixed source

- Repository: https://github.com/HKUDS/Vibe-Trading
- Pinned commit: `c3b33d33836f02b8a1cadade992204b2236b15b4`
- Repository license: MIT
- Repository license blob:
  `08701c0ee954c73edbc0d64178641cadd7faf58a`
- Reviewed at: `2026-08-01`

## Deferred: explicit engineering or data contract needed

### `academic_bab`

- Path: `agent/src/factors/zoo/academic/bab.py`
- Git blob: `38b5f3eec1d7d6de04f121ac1d26cf3fb93da248`
- Upstream expression: negative 252-session beta against the per-date
  equal-weighted mean stock return, then cross-sectional z-score.
- Review: the source honestly labels this as a price-only BAB proxy.  On
  2026-08-01 the candidate pipeline added a fail-closed
  `candidate_pit_member` context and introduced
  `external_academic_bab@1.0.0`.  Its equal-weight market return, rolling
  beta, and cross-sectional z-score all use only same-day PIT members; future
  constituents cannot enter early.  The frozen Candidate Bench run
  `20260801T135427Z-candidate_bench-79a6ec76d251` evaluated the isolated
  candidate and did not admit it: OOS rank IC was 0.0457, but IC IR was only
  0.1384, only one walk-forward fold was available, and the later-window state
  was `decayed_candidate`.  Its lifecycle is therefore
  `admission_evaluated`, not promoted.  Earlier PIT membership and price
  history are needed before the current three-fold policy can be assessed
  fairly; thresholds were not lowered.

### `academic_corr_rewire`

- Path: `agent/src/factors/zoo/academic/corr_rewire.py`
- Git blob: `1bd411676e6192db7a9521db43d00bc68a8d1a4b`
- Upstream expression: negative row-mean absolute change between a trailing
  20-session correlation matrix and the immediately preceding 120-session
  matrix, followed by a cross-sectional z-score.
- Review: the factor is explicitly a structural-risk lens rather than a
  validated return predictor.  Its secondary reference is now pinned to
  `tarvyn-analytics/corrcalc-graphs-pipeline` commit
  `29e804ad713bb77b9ac934528ec061035b83b2e9`, `README.md` blob
  `476e4ee306907303f3711c1c43bd54a32d6cc2f8`, and Apache-2.0 `LICENSE`
  blob `261eeb9e9f8b2b4b0d119366dda99c6fd7d35c64`.  That commit predates the
  pinned Vibe commit.  A real clean-checkout audit passed with evidence hash
  `455be5fdfdc7d62b55d5e13882a53a1df7ba96e65031e5ba72623e2e1aabac14`.
  The candidate was activated, after explicit user approval, as
  `external_vibe_corr_rewire_stability@1.0.0` with lifecycle
  `admission_evaluated`.
  An exact PIT implementation now updates rolling sufficient statistics within
  each of the 20 historical membership regimes and falls back to the fixed
  upstream missing-data algorithm when necessary.  Formula/missing/PIT/
  determinism/causality tests pass; the 500-name x 320-session regression is
  budgeted below 8 seconds.  A full 1,547,603-row PIT run completed in 8.274
  seconds against a frozen 30-second budget (evidence hash
  `ee953adb71c94698aa041201138350fbb5999df0c3d8d6f4f92568b0ebaa18d3`).
  The retrospective stability-premium hypothesis was stored in the isolated
  pending registry before any return Bench, then moved into the active
  candidate registry only after approval.  A combined clean-checkout audit
  of both Vibe and the secondary source passed with hash
  `a6a5b801733dbe0a038e391eca7b98ae2c4bf14d6ea6355df6566340363adba9`.
  The read-only computable readiness gate reports no technical issues (hash
  `0409b415516365acd9ba9dfbff3aaba58459c6a82f9d57acd3aa631baccdd32e`),
  while explicitly recording `activation_authorized=false`.  The subsequent
  approval record is bound to that hash with decision evidence hash
  `32136fb0ae35a2c5e5d9bb555d1886ecfffd2018c712e0ad8dbc62cf48b9f3c7`.
  The schema-v4 successful seven-candidate Bench run
  `20260801T162808Z-candidate_bench-51039ed6d8a2` found OOS rank IC -0.00464,
  IC IR -0.0449, adjusted random-control p-value 1.0, zero positive folds,
  and no redundant pair.  It was not admitted and cannot enter strategy.

## Adapted under an honest proxy name

### `academic_cma`

- Git blob: `010352b22c478a6e5d1ecf24fddb31ea08b9e78f`
- Actual expression: negative 60-session change in log 60-session average
  volume, followed by same-day PIT cross-sectional z-score.
- Resolution: registered independently as
  `external_vibe_inverse_volume_growth@1.0.0`, not as CMA.  Frozen Bench run
  `20260801T141358Z-candidate_bench-4a0b00ce08ad` found OOS rank IC 0.0292,
  IC IR 0.2305, two walk-forward folds, `healthy` decay state, and no redundant
  pair among the other five candidates.  It was not admitted because the
  fixed IC IR, fold-count, and OOS-day gates were not met.

## Blocked under canonical academic names

These files are honest about being OHLCV proxies, but their formulas are not
the canonical factors named in the filenames.  They must not be imported under
canonical Fama-French/CAPM labels.

### `academic_hml`

- Git blob: `44c5637269149128003f80c618056a23d324c8f0`
- Actual expression: negative 252-session price return.
- Reason: long-term reversal proxy, not book-to-market.
- Resolution on 2026-08-02: registered under the honest identity
  `external_vibe_long_term_reversal@1.0.0` with adapter
  `vibe_long_term_reversal`.  Formula, missing value, PIT, determinism,
  causality, and real-data performance evidence pass.
  Technical readiness hash
  `9e27e13b62df32f2298ee0b5caf369a54544c3595ccd82deb20f755d7a023227`
  recorded `activation_authorized=false` until explicit user approval was
  separately bound in decision hash
  `4bf12772d0b5c08200962c7aabb878258a8489268a38fbaf645ef31f20e9f134`.
  Successful eight-candidate Bench
  `20260801T170819Z-candidate_bench-7c9abd98b978` found OOS rank IC
  -0.02716, IC IR -0.10025, one walk-forward fold, adjusted random-control
  p-value 1.0, and no redundant pair.  It was not admitted; lifecycle is
  `admission_evaluated` and strategy authorization remains false.

### `academic_mkt_rf`

- Git blob: `2f8d1819ea62f8f90c15e25346550a0422526ea5`
- Actual expression: each stock's 21-session return z-score.
- Reason: a stock-level momentum ranking, not value-weighted market excess
  return; it also overlaps an existing momentum family.

### `academic_rmw`

- Git blob: `547a1d2c3e3972bf481ce61bf59bc027d46a96d7`
- Actual expression: negative 60-session realized return volatility.
- Reason: low-volatility proxy, not operating profitability; it directly
  overlaps the project's existing low-volatility family.

### `academic_smb`

- Git blob: `3e5fbae60405570fc4e90452096a606817fbe5b8`
- Actual expression: negative log 60-session average of close times volume.
- Reason: dollar-volume/liquidity proxy, not market capitalization; it is also
  likely to overlap the existing illiquidity candidate.

Any future use of the remaining expressions requires a new proxy-specific
factor ID, an honest display name, its own hypothesis, formula-equivalence
tests, and a fresh redundancy review.  The source labels alone are not
sufficient.  The HML-named file above completed this rule under a separate
long-term-reversal identity, received explicit isolated activation approval,
and failed its fresh Bench without entering strategy.
