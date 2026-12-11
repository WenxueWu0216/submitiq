# Eval: `langgraph` on `all` (120 submissions)

backend `replay` · model `claude-opus-5-5` · git `15ad1f8` · 20261209T020706Z
LLM calls by source: {'replay:hand_written': 2, 'replay:miss': 360, 'replay:recorded': 121}
LLM calls by task: {'extract_application': 120, 'extract_email': 120, 'extract_sov': 3, 'plan': 120, 'summary': 120}
> 360 LLM calls had no replay fixture and **abstained** (returned nothing). These numbers measure the non-LLM components only.

| metric | value |
|---|---|
| field precision | 100.0 |
| field recall | 98.8 |
| **field F1** | **99.4** |
| critical-field F1 | 99.8 |
| **decision accuracy** | **100.0** |
| decisions abstained | 0 |
| declines predicted as accept | 0 |
| review-queue rate | 50.8 |
| degraded (model unavailable) | 66.7 |
| silent critical-error rate | 0.0 |
| wrong values stated / flagged | 6 / 83.3 |
| flag recall of all field errors (incl. blanks) | 7.3 |
| flag precision | 8.1 |
| conflict detection P / R | 78.5 / 86.4 |
| document classification acc. | 100.0 |
| latency p50 / p95 (ms, pipeline) | 245 / 7178 |
| LLM latency, recorded (ms/sub) | 7636 |
| cost per submission (USD) | 0.0242 |
| est. prompt tokens / submission | 8473 |
| summary citation validity | 100.0 |

## F1 by field group

| group | P | R | F1 | TP | FP | FN |
|---|---|---|---|---|---|---|
| insured | 100.0 | 99.9 | 99.9 | 1935 | 1 | 2 |
| broker | 99.4 | 99.4 | 99.4 | 477 | 3 | 3 |
| policy | 100.0 | 89.0 | 94.2 | 639 | 0 | 79 |
| coverage | 100.0 | 99.7 | 99.9 | 1074 | 0 | 3 |
| locations | 100.0 | 98.8 | 99.4 | 8133 | 0 | 102 |
| claims | 100.0 | 100.0 | 100.0 | 1085 | 0 | 0 |
| loss_years | 100.0 | 100.0 | 100.0 | 2400 | 0 | 0 |
| totals | 99.6 | 99.6 | 99.6 | 478 | 2 | 2 |

## F1 by application template

| template | F1 |
|---|---|
| A | 99.1 |
| B | 99.6 |
| C | 99.8 |

## Weakest fields (≥5 gold values)

| field | F1 | FP | FN |
|---|---|---|---|
| `policy.quote_needed_by` | 50.9 | 0 | 79 |
| `locations[].alarm_type` | 94.1 | 0 | 30 |
| `locations[].sprinkler_pct` | 96.6 | 0 | 30 |
| `broker.producer_email` | 98.3 | 2 | 2 |
| `locations[].bi_value` | 98.8 | 0 | 11 |
| `broker.producer_name` | 99.2 | 1 | 1 |
| `insured.contact_email` | 99.2 | 1 | 1 |
| `totals.location_count` | 99.2 | 1 | 1 |
| `totals.total_tiv` | 99.2 | 1 | 1 |
| `locations[].contents_value` | 99.2 | 0 | 7 |

## Decision confusion (gold->pred)

accept->accept: 39, decline->decline: 33, refer->refer: 48
