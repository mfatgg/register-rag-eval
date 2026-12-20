# Notices and third-party data

The code in this repository is MIT-licensed (`LICENSE`). It ships no vendor document.
`fetch.py` downloads every source document from its publisher into `work/` (gitignored).
Licences checked at the primary sources on 2026-12-20; this is not legal advice.

| Source | Used for | Licence | In this repository |
|---|---|---|---|
| SunSpec Alliance information models, [github.com/sunspec/models](https://github.com/sunspec/models) (JSON and SMDX, pinned commit) | ground truth for SunSpec questions | Apache-2.0 | facts derived from the models (point names, offsets, types, units, scale factors) in `questions.jsonl`; no model file |
| Victron Energy `dbus_modbustcp`, [github.com/victronenergy/dbus_modbustcp](https://github.com/victronenergy/dbus_modbustcp) (`attributes.csv`, register list xlsx, pinned commit) | ground truth and corpus for Victron questions | MIT, Copyright (c) 2014 Victron Energy BV | register facts in `questions.jsonl`; no data file |
| Victron GX Modbus-TCP manual (PDF export of the Victron wiki) | consistency notes in `spotcheck.py` only | no reuse licence stated | nothing |
| SMA "STP60/SHP75/STPS60 SunSpec Modbus" technical information v1.5 (PDF) | vendor corpus | SMA: internal reproduction for product evaluation; publication needs SMA's approval | nothing; register numbers and page references only. Run files in `runs/` carry chunk ids and SHA-256 hashes, not text |
| Fronius Datamanager SunSpec register maps (xlsx in a zip) | vendor corpus | Fronius: private, non-commercial use; other use needs Fronius's consent | nothing; register numbers only, as above |
| BAAI/bge-small-en-v1.5 via the Qdrant ONNX export `Qdrant/bge-small-en-v1.5-onnx-Q` | local embeddings | MIT | nothing (downloaded on first use) |
| fastembed (Qdrant) | embedding runtime | Apache-2.0 | dependency only |
| Pydantic AI, LangGraph, Anthropic SDK | answer stage | see each package | dependencies only |

SunSpec is a trademark of the SunSpec Alliance; Victron, SMA and Fronius are trademarks of
their owners. This project is not affiliated with any of them. The vendor deviations it
reports are differences between a vendor document and the SunSpec model as found by the
grader on the dates given; they are not a judgement of any product.
