---
name: neg-delegation-full-contract
description: Splits a changelog by section and merges the partial summaries.
tools: Read, Grep
---
Delegate each section to a subagent. Each subagent must return a short report. If a subagent fails or is blocked, tell the user which section is missing.
Keep the partial reports in a checkpoint file so a retry can resume.
