-- A held plan's stored spec is rebuilt into a `TaskSpec` when its card is drawn (`core/api/v1/chat.py`), and the spec is now the goal, the owner's words, the namespace and the steps. A plan held before
-- that carries the fields the rewriter wrote; they are dropped so the card still opens. Rows that have ended keep what they said.
UPDATE runs
SET compiled_spec = json_remove(compiled_spec, '$.constraints', '$.acceptance_criteria', '$.sensitivity', '$.suggested_tier',
                                '$.task_class', '$.context_needed', '$.compiler', '$.compiler_ms')
WHERE status = 'needs_spec' AND json_valid(compiled_spec);
