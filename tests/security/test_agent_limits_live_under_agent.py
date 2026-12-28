"""Where an agent-only limit lives: the `agent` block of `config/policy.json`, nowhere else."""
import json
from pathlib import Path

POLICY = Path(__file__).resolve().parents[2] / "config" / "policy.json"
AGENT_LIMITS = ("max_chain_attempt_seconds", "max_chain_strikes", "max_reviewer_min_words",
                "max_compaction_summary_seconds", "max_compaction_wait_seconds",
                "max_spawned_tasks", "max_join_seconds", "join_poll_ms",
                "join_reserve_seconds", "persona_bytes", "local_window_tokens", "max_memory_snapshots",
                "verify_chain_interval_secs_max", "verify_chain_alert_secs_max",
                "verify_chain_name_chars_max", "verify_chain_topic_chars_max", "verify_chain_reason_chars_max",
                "watch_verify_chain_stale_secs_max", "watch_scheduler_failed_ticks", "max_answer_tokens", "vault_trail_fetch_secs_max",
                "vault_audit_rows_max", "vault_audit_rows_ceiling",
                "sessions_list_default", "sessions_list_max", "sessions_query_chars_max",
                "run_label_chars_max", "export_bytes_max",
                "news_done_window_secs", "max_report_defer_seconds", "catch_up_window_ms",
                "follower_patience_seconds", "settle_margin_seconds", "max_task_tokens", "max_task_tool_calls",
                "max_task_wall_clock_seconds", "max_task_wait_seconds", "approval_card_ttl_secs",
                "compaction_window_percent", "compaction_max_prompt_tokens", "compaction_summary_cap_percent",
                "retention_days_short", "retention_days_long", "retention_days_max",
                "otlp_poll_seconds", "otlp_batch_rows", "otlp_settle_seconds",
                "otlp_hold_max_seconds", "otlp_timeout_seconds", "otlp_backoff_max_seconds",
                "schedule_history_limit", "schedule_recent_rows_max", "subagent_tree_depth_max",
                "skill_repeats", "skill_days", "skill_weekly_cap", "preference_weekly_cap",
                "heavy_helpers", "max_heavy_task_tokens", "max_heavy_group_tokens")
WHERE = ("an agent-only limit (one only core/ reads) belongs in the `agent` object of "
         "config/policy.json, read with rails.agent_optional_positive_int; a top-level key "
         "needs a Go struct field under gateway/")


def test_the_shipped_policy_keeps_agent_only_limits_inside_agent():
    shipped = json.loads(POLICY.read_text())
    stray = [k for k in AGENT_LIMITS if k in shipped]
    assert not stray, f"{POLICY} carries top-level {stray}: {WHERE}"
    agent = shipped.get("agent")
    assert isinstance(agent, dict), f"{POLICY} has no `agent` object: {WHERE}"
    assert sorted(agent) == sorted(AGENT_LIMITS), (
        f"{POLICY} agent block holds {sorted(agent)}, expected {sorted(AGENT_LIMITS)}: {WHERE}")
    for key, value in agent.items():
        assert isinstance(value, int) and not isinstance(value, bool) and value > 0, (
            f"agent.{key} in {POLICY} is {value!r}, not a positive integer")
