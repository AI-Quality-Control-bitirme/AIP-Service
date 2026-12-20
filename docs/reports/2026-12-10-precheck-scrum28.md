# Precheck report on the SCRUM-28 transcripts (2026-12-10)

- model: gemini / gemini-3.5-flash-lite
- prompt_version: precheck@112c493b3438
- catalog_version: v1
- rules_version: v1
- precheck_max_tool_rounds: 3
- note: produced with precheck@112c493b3438; the prompt changed afterwards (unknown-call-date rule), not re-run.

## Per call

| call | expected call type | got call type | expected products | got products | call type ok | products ok | both ok | LLM-round records | backfill records | requests | input tokens | output tokens | flags | error |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| T01 | booking | booking | DLX-FLEX, DLX-NRF | DLX-FLEX, DLX-NRF | True | True | True | 2 | 3 | 2 | 3042 | 288 | 0 |  |
| T02 | cancellation | cancellation | DLX-NRF | DLX-NRF | True | True | True | 1 | 1 | 2 | 2716 | 177 | 2 |  |
| T03 | enquiry | enquiry | DLX-FLEX, DLX-NRF | DLX-FLEX, DLX-NRF | True | True | True | 2 | 3 | 3 | 4344 | 341 | 0 |  |
| T04 | date_change | date_change | STD-FLEX | STD-FLEX | True | True | True | 1 | 2 | 2 | 2780 | 167 | 0 |  |
| T05 | complaint | complaint | FAM-FLEX | - | True | False | False | 0 | 1 | 1 | 1281 | 102 | 0 |  |
| T06 | booking | booking | FAM-FLEX | FAM-FLEX | True | True | True | 0 | 3 | 1 | 1409 | 166 | 0 |  |
| T07 | cancellation | cancellation | STD-FLEX | STD-FLEX | True | True | True | 1 | 2 | 2 | 2574 | 184 | 0 |  |
| T08 | booking | booking | STD-FLEX | STD-FLEX | True | True | True | 1 | 2 | 2 | 2760 | 189 | 0 |  |

## Totals

| measure | value |
|---|---|
| call type | 8/8 |
| product set | 7/8 |
| both | 7/8 |
| total tokens | 22520 |
| total requests | 15 |

## Flags

- T01: none
- T02: stay: only one date given, both cleared; availability: skipped, stay dates unknown
- T03: none
- T04: none
- T05: none
- T06: none
- T07: none
- T08: none
