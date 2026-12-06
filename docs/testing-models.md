# Low-cost provider profiles

Verified against official model documentation on 2026-11-12:

| CLI selection | Model | Input / output per million tokens |
|---|---|---|
| `--provider openai` | `gpt-6-luna` | $0.10 / $0.50 |
| `--provider anthropic` | `claude-haiku-5-5` | $0.10 / $0.50 for prompts up to 100K tokens |

Sources: [OpenAI models](https://developers.openai.com/api/docs/models),
[Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing).
Availability still depends on the provider account. No paid provider call has succeeded here.

Each question makes at most one model planning call, with 512 maximum output tokens,
zero automatic retries, and no fallback to another provider. OpenAI's test profile disables
reasoning. The guarded executor retains its two MCP tool-call limit. These are per-request
limits, not an account-wide dollar spending cap. Set provider account spending controls too.
For illustration, 3,000 input + 512 output tokens cost about $0.00056 at these rates.

```sh
uv sync --extra agent --extra openai --extra anthropic
export MCP_APPROVED_TOOLS=get_contract_account,get_fica_open_balance,get_fica_due_balance
uv run fica-mcp-agent --env-file .env --mock --provider openai --account 20000140 --case-id open_balance --trace artifacts/openai-test.json 'What is the open balance for Contract Account 20000140?'
uv run fica-mcp-agent --env-file .env --mock --provider anthropic --account 20000140 --case-id open_balance --trace artifacts/anthropic-test.json 'What is the open balance for Contract Account 20000140?'
```

These commands use real paid LLM calls with synthetic SAP records. Add `--langgraph` once
its dependencies work. Use `.env.agent` instead if keys are moved out of server `.env`;
the strict SAP server still rejects agent-only keys in its own configuration file.
No credentials were moved or rewritten by profile configuration.

Without `--provider`, `MCP_MODEL_PROVIDER` and `MCP_MODEL` override defaults (OpenAI Luna).
With `--provider`, the matching test model is chosen even if `MCP_MODEL` names a different
provider's model. `MCP_MODEL_MAX_TOKENS` defaults to 512 and must be 128–2048.
Automatic LangSmith uploads remain disabled; local redacted traces are retained.
