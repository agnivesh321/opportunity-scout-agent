# Elastic Agent Builder Tools

Use these as the Elastic Agent Builder tool definitions for the `opportunity-scout` index. Expose them through Elastic's MCP server, then connect Google Cloud Agent Builder to that MCP endpoint.

## Tool: opportunity_search

Purpose: retrieve relevant opportunities for the user's mission.

Suggested ES|QL:

```esql
FROM opportunity-scout
| WHERE score >= ?min_score
| WHERE trust_score >= ?min_trust
| WHERE search_text MATCH ?query OR kind LIKE ?kind
| SORT score DESC
| LIMIT ?limit
```

Inputs:

```json
{
  "query": "hackathon bounty grant audit contest",
  "kind": "*",
  "min_score": 0,
  "min_trust": 50,
  "limit": 10
}
```

## Tool: opportunity_risk_queue

Purpose: show candidates that should be rejected or manually reviewed before action.

Suggested ES|QL:

```esql
FROM opportunity-scout
| WHERE risk IS NOT NULL AND risk != "-"
| KEEP name, url, kind, score, reward_usd, trust_score, risk
| SORT score DESC
| LIMIT ?limit
```

## Tool: opportunity_deadline_rollup

Purpose: summarize deadlines and source types for planning.

Suggested ES|QL:

```esql
FROM opportunity-scout
| STATS count = COUNT(*), max_score = MAX(score), max_reward = MAX(reward_usd) BY kind, source
| SORT max_score DESC
| LIMIT ?limit
```

## Tool: opportunity_write_memory

Purpose: write a human-approved note back into Elastic after the agent produces a plan.

Recommended fields:

```json
{
  "@timestamp": "2026-05-31T00:00:00Z",
  "opportunity_id": "stable id",
  "name": "source opportunity name",
  "agent_note": "human-approved next action",
  "decision": "selected | rejected | deferred",
  "reason": "short reason"
}
```
