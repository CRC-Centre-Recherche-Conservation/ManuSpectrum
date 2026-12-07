"""Version of the terms of use (`views/pages/terms.htm`).

`TERMS_VERSION` is the date of the text users accept. `TERMS_DIGEST` is the
sha256 of the English template source followed by the French entries of the
catalogue that come from it (`tests/test_about_pages.TermsDigestTests`
recomputes it). When the digest test fails, bump `TERMS_VERSION` if users must
accept the terms again, then update `TERMS_DIGEST`; for a typo fix, update
`TERMS_DIGEST` only.
"""

TERMS_VERSION = "2026-12-03"
TERMS_DIGEST = "9e6123c2da49cd06db49e0929086bd6eff98fad8c77a67551e50b75067af4375"
