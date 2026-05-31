# Opportunity Scout Agent

Submission package for the Google Cloud Rapid Agent Hackathon.

## Chosen Angle

The strongest part of this project is the opportunity miner, not the passive earning watchdog.

The passive watchdog is useful local automation, but it is hard to judge, platform-specific, and too close to "keep sessions alive" tooling. The opportunity miner is safer and stronger for the hackathon: it scans public opportunity sources, ranks pre-funded work, screens risk, and produces a clear human-approved queue.

The submission angle is:

> A Gemini-powered Opportunity Scout Agent for zero-capital builders that finds legitimate hackathons, grants, responsible bounties, and audit contests, then uses Elastic MCP-backed search memory to plan the next safe action.

Recommended partner track: **Elastic**.

## Why Elastic

The project naturally produces unstructured snippets, source URLs, scores, reward estimates, risk notes, and final decisions. Elastic is the best fit because the agent needs searchable memory, hybrid retrieval, ES|QL rollups, and MCP tools over indexed opportunity data.

The intended hackathon architecture is:

```mermaid
flowchart LR
  A["Public opportunity feeds"] --> B["opportunity_miner.py"]
  C["Manual cooldown / task config"] --> B
  B --> D["Opportunity Scout Cloud Run API"]
  D --> E["Elastic opportunity-scout index"]
  E --> F["Elastic Agent Builder MCP tools"]
  F --> G["Google Cloud Agent Builder + Gemini"]
  D --> G
  G --> H["Human-approved action plan"]
```

## Local Demo

Run the safe offline demo first:

```powershell
python rapid_agent_submission/opportunity_scout_agent.py demo --no-fetch
```

Or use the wrapper:

```powershell
powershell -ExecutionPolicy Bypass -File rapid_agent_submission/scripts/run_demo.ps1
```

Artifacts are written to `rapid_agent_submission/demo_output/`:

- `dashboard.html` - judge-friendly local dashboard
- `opportunity_brief.md` - 3-minute demo narration source
- `agent_plan.json` - machine-readable plan
- `opportunities.json` - ranked opportunity data
- `elastic_bulk.ndjson` - bulk data load for Elastic
- `agent_trace.json` - tool/action trace
- `agent_builder_payload.json` - submission wiring summary

With network scanning:

```powershell
python rapid_agent_submission/opportunity_scout_agent.py demo
```

With Gemini planning:

```powershell
$env:GOOGLE_API_KEY="YOUR_KEY"
$env:GEMINI_MODEL="gemini-2.5-flash"
python rapid_agent_submission/opportunity_scout_agent.py demo --llm always
```

Run the local API:

```powershell
python rapid_agent_submission/opportunity_scout_agent.py serve --host 127.0.0.1 --port 8080
```

Then:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/mission -Body '{"no_fetch":true}' -ContentType 'application/json'
```

## Google Cloud Agent Builder Setup

1. Deploy the backend to Cloud Run using `rapid_agent_submission/agent_builder/cloud_run.Dockerfile`.
2. Create a Google Cloud Agent Builder agent and select a Gemini model available to your project.
3. Add the Cloud Run API as an extension using `rapid_agent_submission/agent_builder/openapi.yaml`.
4. Create an Elastic Serverless project in a Google Cloud region.
5. Create the `opportunity-scout` index using `rapid_agent_submission/elastic/index_template.json`.
6. Bulk load `rapid_agent_submission/demo_output/elastic_bulk.ndjson`.
7. In Elastic Agent Builder, define the tools from `rapid_agent_submission/elastic/agent_builder_tools.md`.
8. Expose those tools through Elastic's MCP server.
9. Connect Google Cloud Agent Builder to the Elastic MCP endpoint.
10. Paste `rapid_agent_submission/agent_builder/system_instructions.md` into the agent instructions.

## Demo Video Flow

1. Show the problem: small builders waste time chasing low-trust, low-EV, or unsafe "earning" leads.
2. Run `python rapid_agent_submission/opportunity_scout_agent.py demo --no-fetch`.
3. Open `rapid_agent_submission/demo_output/dashboard.html`.
4. Show the primary recommendation and the rejected/deferred list.
5. Show `elastic_bulk.ndjson` and explain that Elastic MCP turns this into searchable agent memory.
6. Show Agent Builder instructions and the `/mission` Cloud Run extension.
7. Close with the human approval guardrail: the agent plans and prepares, but the builder approves submissions.

## Submission Checklist

- Hosted project URL: Cloud Run service URL or Agent Builder web app URL.
- Public source repository URL.
- Open source license at repository root.
- Demo video around 3 minutes.
- Selected track: Elastic.
- Devpost form completed before the official deadline. The public Devpost page currently lists June 11, 2026 at 2:00 PM PDT; use June 9 as an internal freeze date if you want a buffer.

## Safety Position

This submission intentionally avoids the risky parts of "passive earning" automation.

- No CAPTCHA solving.
- No fake accounts.
- No private API scraping.
- No auto-claims.
- No gambling or guaranteed-profit claims.
- No security testing outside explicit program scope.
- Testnet tokens and passive points are not represented as cash.
