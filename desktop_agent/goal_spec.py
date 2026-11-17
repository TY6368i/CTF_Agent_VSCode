"""Evidence rules shared by bounded CTF goal types.

This module checks observed candidate text. Platform acceptance remains a
separate fact and must never be inferred from terminal output.
"""


def verified_output_candidates(required, candidates, evidence, history, *,
                               min_evidence=1, min_candidate_length=4):
    """Require every named candidate to appear in a cited terminal result."""
    if (not isinstance(required, (tuple, list)) or not required
            or any(not isinstance(label, str) or not label for label in required)
            or len(set(required)) != len(required)
            or not isinstance(candidates, dict) or set(candidates) != set(required)
            or not isinstance(evidence, list) or len(evidence) < min_evidence
            or any(not isinstance(ident, str) for ident in evidence)
            or len(set(evidence)) != len(evidence)):
        return False
    values = [candidates[label] for label in required]
    if (any(not isinstance(value, str) or not min_candidate_length <= len(value) <= 200
            for value in values)
            or len(set(values)) != len(values)):
        return False
    outputs = {}
    for row in history:
        if not isinstance(row, dict) or not isinstance(row.get('result'), dict):
            continue
        output = row['result'].get('output')
        if isinstance(row.get('id'), str) and isinstance(output, str) and output:
            outputs[row['id']] = output
    if any(not isinstance(ident, str) or ident not in outputs for ident in evidence):
        return False
    return all(any(value in outputs[ident] for ident in evidence) for value in values)
