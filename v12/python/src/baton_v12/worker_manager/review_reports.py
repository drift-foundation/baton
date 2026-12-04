"""Closed review-report observations and their operator words; no decisions."""

# Mirrored by the dependency-free tools.job_observation renderer; tests bind
# the closed words so standalone status readers need no manager imports.
REPORT_STATES = ("missing", "empty", "malformed", "unclassified", "usable", "not-read", "unable", "attachment-missing")


def review_report_sentence(observation):
    """Unknown evidence never supplies a sentence; historical evidence is classified upstream."""
    if not isinstance(observation, dict) or observation.get("known") is not True:
        return ""
    state = observation.get("value")
    wording = {"missing": "review report missing", "empty": "review report empty",
               "malformed": "review report malformed", "unable": "reviewer declared unable",
               "attachment-missing": "response attachment missing", "unclassified": "no usable report"}
    if not isinstance(state, str) or state not in wording:
        return ""
    sentence = "Review held: " + wording[state]
    diagnostic = observation.get("diagnostic")
    if isinstance(diagnostic, str) and diagnostic:
        sentence += " (" + "".join(ch if ch.isprintable() else " " for ch in diagnostic[:512]) + ")"
    return sentence
