# Read-only AgentVerse execution-boundary audit

Inspect the current workspace for concrete risks in the agent execution boundary, especially session launch, permission handling, memory persistence, skill persistence and API exposure.

Report at most three findings. For each finding include:
- severity and confidence;
- exact file path and line range;
- the observed code behavior;
- why it matters and a practical reproduction or verification step;
- a minimal remediation direction.

Separate confirmed behavior from inference. Do not modify files, execute shell commands, contact external services, or invent test results. If you cannot verify a finding from readable source, say so explicitly.
