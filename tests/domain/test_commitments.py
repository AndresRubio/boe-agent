"""The label that says the figures are commitments and not payments.

The sentence is written out here once: commands and pages print the constant, so rewording it means changing this
test on purpose."""

from boe_agent.domain.commitments import COMMITMENTS_LABEL


def test_the_label_says_commitments_and_not_payments():
    assert COMMITMENTS_LABEL == (
        "The figures are commitments (grants awarded, contracts formalized), not payments:"
        " what was granted or awarded is not what was paid."
    )


def test_it_is_a_single_line_with_no_characters_to_escape():
    # One line, printed by the command and painted by the page as it is.
    assert "\n" not in COMMITMENTS_LABEL
    assert not set("&<>\"'") & set(COMMITMENTS_LABEL)
