"""The label every published figure carries: it measures commitments, not payments.

It lives here because several commands print it and every web page shows it. It stays out of the chat prompt,
whose fingerprint the baked model pins."""

#: One line with nothing to escape in HTML.
COMMITMENTS_LABEL = (
    "The figures are commitments (grants awarded, contracts formalized),"
    " not payments: what was granted or awarded is not what was paid."
)
