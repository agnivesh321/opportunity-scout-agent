param(
  [switch]$NoFetch = $true,
  [string]$Goal = "Find the best legitimate, zero-capital opportunity I can pursue this week.",
  [string]$Llm = "auto"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$ArgsList = @(
  "$Root\opportunity_scout_agent.py",
  "demo",
  "--config", "$Root\demo_config.json",
  "--state-dir", "$Root\demo_output\state",
  "--output-dir", "$Root\demo_output",
  "--goal", $Goal,
  "--top", "5",
  "--llm", $Llm
)

if ($NoFetch) {
  $ArgsList += "--no-fetch"
}

python @ArgsList
