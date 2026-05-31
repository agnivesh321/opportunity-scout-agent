# Devpost Submission Draft

## Project Name

Opportunity Scout Agent

## Tagline

A Gemini and Elastic MCP-powered scout that turns public opportunity feeds into a safe, ranked action plan for zero-capital builders.

## Track

Elastic

## Inspiration

Small builders often waste scarce time on low-quality "earning" leads: speculative passive points, expired contests, risky bounty pages, and referral-heavy schemes. This agent reframes the problem as a search and planning workflow: find legitimate pre-funded opportunities, screen them, and create a human-approved action queue.

## What It Does

Opportunity Scout Agent scans configured public feeds and manual task sources, ranks opportunities by reward signal, trust, effort, and risk, and produces a primary recommendation plus next actions. It exports opportunity memory to Elastic so Google Cloud Agent Builder can retrieve it through Elastic MCP tools while Gemini plans the final workflow.

## How It Uses Google Cloud And Gemini

The project includes a Cloud Run-ready backend exposing `/mission` for fresh scans and demo artifacts. Google Cloud Agent Builder can call this backend as an extension and use Gemini for multi-step planning over the Elastic MCP tool results.

## How It Uses Elastic MCP

The agent writes ranked opportunity memory into an `opportunity-scout` Elastic index. Elastic Agent Builder tools provide MCP-accessible search, risk queue, rollup, and memory-write capabilities. Google Cloud Agent Builder connects to Elastic's MCP endpoint and uses those tools as the agent's retrieval and memory layer.

## What Is New Versus The Original Scripts

The original repository had useful scripts, but no hackathon artifact. This package adds a submission-ready agent wrapper, demo config, Cloud Run API, Agent Builder instructions, Elastic index/tool templates, generated dashboard, trace files, and a Devpost-ready summary.

## Guardrails

The agent does not auto-claim rewards, solve CAPTCHAs, create fake accounts, fake activity, automate referrals, scrape private APIs, or perform security testing outside explicit scope. It prepares and ranks work for human approval.
