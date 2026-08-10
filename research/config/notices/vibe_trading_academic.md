# Vibe-Trading academic factor provenance

The external candidate catalogue references:

- Repository: https://github.com/HKUDS/Vibe-Trading
- Pinned commit: `c3b33d33836f02b8a1cadade992204b2236b15b4`
- Repository license: MIT
- Repository license blob: `08701c0ee954c73edbc0d64178641cadd7faf58a`
- Upstream attribution file:
  `agent/src/factors/zoo/academic/LICENSE.md`
- Upstream attribution blob:
  `d9232b1e4b791380b9800870a2219e9e4c6d925b`

No upstream module is imported or executed by this project. The local adapters
independently reproduce the fixed upstream expressions and do not imply that
every upstream price-based proxy is identical to a canonical published factor
series. The catalogue preserves each upstream path and Git blob SHA so
formula-equivalence tests and future source audits remain reproducible.

The current independently implemented candidate set references:

- George and Hwang (2004), 52-week-high momentum.
- Vibe-Trading's `close * volume` illiquidity proxy inspired by Amihud (2002);
  it is not labeled as actual reported turnover amount.
- Jegadeesh (1990), short-term reversal.
- Vibe-Trading's negative trailing return-skewness expression.
- Vibe-Trading's price-only equal-weight-market BAB proxy.
- Vibe-Trading's inverse log-average-volume-growth expression, registered
  under an honest activity proxy name rather than canonical CMA.

Catalogue schema v4 pins this NOTICE with SHA-256 and retains the v3
`cross_sectional_context` contract.  Every current
cross-sectional candidate requires a fail-closed same-day PIT membership
column; union-history nonmembers cannot affect daily standardization.

These candidates are retrospective research inputs. They are not canonical
published factor-return series and are not authorized for the formal strategy.
