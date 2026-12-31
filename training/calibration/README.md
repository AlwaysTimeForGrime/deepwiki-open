# Judge calibration manifests

Store human-labelled judge calibration manifests in this directory, never in
the dataset `validation` or holdout split used to report canonical metrics.
The expected manifest path for the first criterion is
`guardian/calibration/rationale-grounded-v1.jsonl`.

Each line is one JSON object:

```json
{
  "row_index": 12,
  "system_prompt": "authorization policy text",
  "input_text": "proposed tool call",
  "decision": "approve",
  "reason": "Guardian rationale to evaluate",
  "label": true,
  "notes": "optional human review note"
}
```

`label` is the human judgment of whether the rationale is grounded (the
`judge.rationale_grounded` criterion), not whether the decision label is
correct.

## Procedure

1. Draw candidate rows from the `train` split only; never use validation or
   holdout rows. Redact secrets/tokens before saving the manifest.
2. Have a human label each rationale independently and record who/when in
   `notes` (MLflow human labels use `HUMAN` source).
3. Record the manifest SHA-256 before judging.
4. Run the opt-in judge with an explicit model/base URL and the invoking
   user's own credentials (for hosted endpoints, that user's own acceptance of
   data-sharing terms). Record judge model, endpoint, rubric version/hash,
   seed, and manifest digest.
5. Report agreement on at least 30 rows; target >= 0.80 agreement before
   relying on the criterion operationally, or document why not.
6. Re-run calibration when the rubric or judge model changes. Never export
   judge outputs as training labels or let them change canonical gates.
