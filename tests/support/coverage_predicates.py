"""The predicates only `v_coverage` may define: no metric view carries a coverage figure.

Two definitions of one share agree until the day one changes. A bare `face_amount` is not
coverage, but no view may add it up, so it is listed too. Regular expressions for
`re.search(..., flags=re.IGNORECASE)` over `pg_get_viewdef`, by name.
"""

FORBIDDEN = {
    "null beneficiary_nif": r"\bbeneficiary_nif\s+IS\s+NULL\b",
    "resolved_at": r"\bresolved_at\b",
    "discarded_records": r"\bdiscarded_records\b",
    "aid_exceeds_face_amount": r"\baid_exceeds_face_amount\b",
    "bare face_amount": r"\bface_amount\b",
    "unattributed": r"unattributed|not[\s_]+attributed",
    "percentage": r"percentage|\bpct\b",
    "v_coverage": r"\bv_coverage\b",
}
