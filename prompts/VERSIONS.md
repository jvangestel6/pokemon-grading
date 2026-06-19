# Prompt Version Changelog

## v3.0-phase3-reviewer
- Reviewer system prompt added (`reviewer.system.md`)
- Three explicit failure-mode checks: image-quality hallucination, false-confidence, process violation
- Reviewer output: verdict (accept/tweak/discount), corrected probabilities, failure_modes_detected, notes

## v2.0-phase2-rag
- Proposer prompt converted to template with `{rubric_snippets}` placeholder
- Hardcoded rubric replaced by dynamically retrieved RAG chunks
- rubric_ref values now drawn from rag/corpus documents at retrieval time
- Fallback to v1.0 hardcoded snippets if RAG index not built

## v1.0-phase1
- Initial proposer system prompt
- Hardcoded PSA and ACE rubric summaries (no RAG)
- Four-pillar evaluation: centering, corners, edges, surface
- Strict JSON output schema enforced
