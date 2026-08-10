# Vibe-Trading Qlib158 provenance review

Status: `license_declaration_conflict`; do not register these factors as
`computable` until the conflict is resolved and the attribution is reviewed.

Primary snapshot:

- Repository: https://github.com/HKUDS/Vibe-Trading
- Commit: `c3b33d33836f02b8a1cadade992204b2236b15b4`
- Root license: MIT
- Root license blob: `08701c0ee954c73edbc0d64178641cadd7faf58a`

Reviewed pure OHLCV files:

- `qlib158_rsv20`: `agent/src/factors/zoo/qlib158/rsv20.py`, blob
  `05d5fe5126e8706000ebde1ece70119445d8814e`
- `qlib158_kmid2`: `agent/src/factors/zoo/qlib158/kmid2.py`, blob
  `f342392434eb53c9be13cdc71d4b194d253259c4`
- `qlib158_vstd20`: `agent/src/factors/zoo/qlib158/vstd20.py`, blob
  `894ebadd4a2956ce36ab8f1f6f3e9dbeb090b3bb`
- `qlib158_wvma20`: `agent/src/factors/zoo/qlib158/wvma20.py`, blob
  `335a47af13c7cdaea53c1010a21ad7c1518ed461`

Each reviewed file says it was adapted from:

- Repository: https://github.com/microsoft/qlib
- Commit: `d5379c520f66a39953bad76234a7019a72796fd0`
- Integration entry path: `qlib/contrib/data/handler.py`
- Integration entry blob: `2fe5258daa7eeaf6b308e662a9003563bd8e5c19`
- Actual formula definition path: `qlib/contrib/data/loader.py`
- Formula definition blob: `4d11f3a34cc1d12728723956c8e9324556eee8e3`

The handler delegates feature construction to the loader; it does not contain
the four formulas itself. A future direct-Qlib review manifest must therefore
bind the `loader.py` blob above (and the exact formula identifier), rather than
using only the handler blob as formula evidence.

The Vibe file headers label that source as Apache-2.0, while the pinned Qlib
root `LICENSE` is MIT with blob
`9e841e7a26e4eb057b24511e7b92d42b257a80e5`. This review does not guess which
declaration controls. The four entries remain discovery candidates only. A
future import must preserve both snapshots, resolve the license declaration,
record a `secondary_attributions` entry, independently reimplement the formula,
and add formula-equivalence tests before becoming `computable`.
