# ATHENA v1.3.1 — An Open-Source Operating System for AI

> Not another chatbot. An operating system for AI — provider-agnostic, memory-driven, and everywhere you are.

---

## Why ATHENA?

AI has become fragmented. One assistant lives in ChatGPT, another in Claude, another in Gemini, another on your desktop. Every conversation starts from scratch. Every ecosystem locks you in. Your work is scattered across apps that don't talk to each other and don't remember you between sessions.

ATHENA exists to unify those experiences into one persistent assistant that belongs to the user, not the provider.

---

## What This Is

Most AI assistants belong to a company. ChatGPT belongs to OpenAI. Claude belongs to Anthropic. Gemini belongs to Google.

**ATHENA belongs to you.**

It's infrastructure, not intelligence. You bring the API keys, the provider, the messaging platforms, and the memory. ATHENA orchestrates all of it into one persistent assistant that lives across every surface you use — Telegram, Discord, WhatsApp, desktop, browser — remembering your projects, your preferences, and your goals without you re-explaining yourself every session.

Think of it as Windows, but for AI: an operating system that applications (models) plug into, not a product that locks you into one model.

---

## Core Philosophy

1. **The AI belongs to the user.** No subscriptions. You provide the keys, the provider, the model. Nothing belongs to the platform.
2. **The AI exists everywhere.** Same assistant on Telegram, Discord, WhatsApp, desktop, or browser.
3. **The AI remembers.** Projects, preferences, career goals, past conversations — without resending context every time.
4. **The AI works, not just responds.** Scheduled jobs, browsing, file reading, repo analysis — running while you do something else.
5. **The AI costs almost nothing.** Free-tier providers (OpenRouter, Gemini, Groq, Ollama) are first-class citizens, not afterthoughts.

---

## Architecture at a Glance

ATHENA is a backend engine plus thin interfaces:

| Layer | Purpose |
|---|---|
| **Backend Engine** | FastAPI HTTP server — loads config, wires provider/memory/messaging/tools, serves the API |
| **Telegram Bot** | Primary interface — chat, `/setup`, commands, proactive notifications |
| **REST API** | Scriptable interface for any client (curl, CI, custom UIs) |

Setup happens in chat with `/setup`. The only contract between interfaces and the backend is `config.json`; no raw secrets ever touch that file.

Full technical breakdown: [Docs/ARCHITECTURE.md](./Docs/ARCHITECTURE.md)
Deployment guide: [Docs/DEPLOY.md](./Docs/DEPLOY.md)
Environment variables: [Docs/ENV_VARS.md](./Docs/ENV_VARS.md)

---

## Features — v1.3.1

### Multi-Provider AI Routing
Route every request through a single interface regardless of which provider is configured. Swap providers by changing one line in `config.json` — zero code changes.

| Provider | Type |
|---|---|
| OpenRouter | Cloud — unified access to hundreds of models |
| OpenAI | Cloud — GPT series |
| Anthropic | Cloud — Claude series |
| Google Gemini | Cloud — Gemini series |
| Groq | Cloud — fast inference |
| Moonshot / Kimi | Cloud — Kimi series |
| Z.AI / GLM | Cloud — GLM series |
| Ollama | Local — runs entirely on your machine, no API key |

Each provider declares its capabilities (vision, streaming, function calling) upfront. The router checks before attempting unsupported calls instead of letting them fail silently.

---

### Messaging Everywhere

Every platform normalizes to the same internal message shape. The same assistant responds to Telegram, and later Discord, WhatsApp, and every other configured platform — without duplicated logic.

| Platform | Status |
|---|---|
| Telegram | v1 — full bot integration with long polling |
| Discord | Config ready — module wired |
| WhatsApp | Config ready |
| Email | Config ready |
| Google Chat | Config ready |
| SMS (Twilio) | Config ready |
| Home Assistant | Config ready |

Platforms with "Config ready" are fully wired into the startup sequence. Adding the bot token (env var, `scripts/bootstrap.py`, or `/setup`) activates them.

---

### Layered Memory

ATHENA stores conclusions, not raw data. Four layers with distinct lifetimes:

| Layer | Contents | Lifetime |
|---|---|---|
| Short-term | Current conversation turns | Session |
| Long-term | Projects, preferences, goals, interests | Permanent |
| Project | Active repo, current task, stack details | Until task changes |
| Preference | How you like things done | Permanent |

Backed by SQLite. The memory API is the only thing that touches the database — no module accesses it directly.

---

### Context Engine

Instead of dumping the full conversation history and all memories into every prompt, the Context Engine selects only what is relevant to the current query. Keyword-based relevance scoring in v1, with vector-based retrieval planned for v2.

---

### Tool System

Every capability is an independent, self-registering tool. The LLM sees available tools and decides when to call them. Adding a new tool means writing one file — no router edits, no conditional branches.

| Tool | Description |
|---|---|
| `web_search` | DuckDuckGo search — live answers to current-events questions |
| `terminal` | Execute shell commands on the local machine |
| `filesystem` | Read, write, and list local files |
| `python` | Execute Python code locally |
| `git` | Run git commands in local repositories |
| `ollama` | Call a local Ollama model directly as a tool |
| `docker` | Manage Docker containers and images |

Tools are enabled per-user in `config.json`. Disabled tools are never registered and never visible to the LLM.

---

### Desktop Agent

When your machine is on, the Desktop Agent exposes local tools (terminal, filesystem, Git, Python, Docker, Ollama) to the same tool router used by the cloud backend. When your machine is off, the assistant degrades gracefully to cloud-only tools rather than failing.

Capability detection runs at startup: the agent probes for `git`, `ollama`, and `docker` and flags only what is actually available.

---

### Job System & Scheduler

Long-running or recurring tasks become Jobs instead of blocking requests.

- Cron-expression scheduling stored in SQLite
- Worker loop with per-job checkpointing
- Retry with configurable max attempts
- Job completion triggers a notification via configured messaging platforms
- `DailyBriefingJob` ships as a built-in example

---

### Notifications

The `NotificationEngine` stores every sent notification in the database and can dispatch through any configured messaging platform. History is available at `/api/notifications`.

---

### HTTP API

A FastAPI server exposes every backend capability over HTTP so any client — Telegram, scripts, CI, custom UIs — can communicate with it. All endpoints return structured JSON.

| Endpoint | Method | Description |
|---|---|---|
| `/health` | GET | Lightweight health check for Render / load balancers |
| `/api/status` | GET | Full status: provider, model, memory, jobs, health, metrics, uptime |
| `/api/diagnostics` | GET | Startup diagnostics and system info |
| `/api/config` | GET | Current config (secrets stripped) |
| `/api/config/validate` | POST | Validate a config dict without applying it |
| `/api/config/apply` | POST | Write config.json and re-initialise all modules |
| `/api/secrets/set` | POST | Store a secret in the OS keyring or .env |
| `/api/chat` | POST | Send a message and get a response |
| `/api/jobs` | GET | List all jobs |
| `/api/jobs/{job_id}` | GET | Single job by ID |
| `/api/metrics` | GET | Collected metrics (counters, gauges, timers) |
| `/api/logs` | GET | Recent log lines from any log stream |
| `/api/memory` | GET | Memory entries for a user |
| `/api/notifications` | GET | Recent notifications |
| `/api/cron` | GET | Enabled cron schedules |
| `/api/capabilities` | GET | Provider and desktop capability flags |
| `/api/recovery` | GET | Circuit breaker and failure state |
| `/api/dashboard` | GET | Aggregated metrics panel (uptime, jobs, AI, Telegram, errors, memory) |
| `/api/git-learning/scan` | POST | Scan a repo and extract structured summary into Project memory |
| `/api/git-learning/jobs` | GET | All git_learning jobs from the job store |
| `/api/automation/run` | POST | Execute a named built-in or inline multi-step workflow |
| `/api/automation/workflows` | GET | List all available built-in automation workflows |

Interactive docs available at `/api/docs` (Swagger) and `/api/redoc`.

---

### Secrets Management

API keys, bot tokens, and every other credential are resolved at runtime and never written to `config.json`. The file stores only a `secret_ref` key.

```
/setup collects secret (or env var / scripts/bootstrap.py)
    ↓
Written to .secrets.env (server/Render) or OS keyring (desktop)
    ↓
config.json stores only: "secret_ref": "provider.openai.api_key"
    ↓
Backend resolves at boot, in memory only — never logged
```

The logging layer redacts any resolved secret value before it reaches any log file or console output.

---

### Health, Metrics, Diagnostics & Recovery

| Subsystem | What it does |
|---|---|
| `HealthChecker` | Registered health checks per module; overall status is healthy / degraded / unhealthy |
| `MetricsRegistry` | Counters, gauges, and timers collected in memory |
| `DiagnosticsManager` | Startup timeline (which modules loaded), system info, uptime |
| `RecoveryManager` | Failure recording, circuit breaker per component, exponential-backoff retry |

### Git Learning

Scans a local git repository and extracts a structured summary written directly into Project memory:

- Repository purpose (first paragraph of README)
- Programming languages in use (by file extension frequency)
- Frameworks detected (from `requirements.txt`, `package.json`, etc.)
- Architectural pattern (inferred from folder/file names)
- Open tasks (TODO / FIXME / HACK comments across source files)
- Recent commit messages (last 10 via `git log`)
- Current branch

Output is stored as `repo.<name>.summary`, `repo.<name>.languages`, `repo.<name>.frameworks`, and `repo.<name>.open_tasks` in Project memory, making it immediately available to the Context Engine.

A `git_learning` job type is registered at startup so scans can be scheduled via the cron system.

---

### Automation Engine

The Automation Engine chains desktop tools into multi-step workflows without blocking the event loop:

- **Sequential execution** — steps run in order; output of step N available as `{step_N}` in later params
- **Stop-on-failure** — optionally halts the workflow at the first failed step
- **Built-in workflows** — `git_status`, `python_env_info`, `project_health` ship out of the box
- **Inline workflows** — define any workflow as JSON in the request body
- **Full audit trail** — per-step duration, success/failure, and output returned in the response

---

### Multi-Provider Manager & Auto Router

Every provider lives behind one **`ProviderManager`** that owns the persistent, per-provider configuration (enabled flag, `secret_ref`, default model). Switching providers or models is a single runtime command (`/provider`, `/model`, `/auto`) — identical whether issued from REST, Telegram, or the Dashboard, because every interface routes through the same `handle_message` dispatcher.

- **Manual mode** — a single active provider/model you choose.
- **Auto mode** — the **`AutoRouter`** scores all configured providers by cost, capability, and recent health, then picks the best one per request. Toggle with `/auto`.
- Provider switching is persisted atomically to `config.json` and reflected everywhere instantly.

| Provider | Type |
|---|---|
| OpenRouter | Cloud — unified access to hundreds of models |
| OpenAI | Cloud — GPT series |
| Anthropic | Cloud — Claude series |
| Google Gemini | Cloud — Gemini series |
| Groq | Cloud — fast inference |
| Moonshot / Kimi | Cloud — Kimi series |
| Z.AI / GLM | Cloud — GLM series |
| Ollama | Local — runs entirely on your machine, no API key |

---

### Global Persona

One active persona for **all** interfaces (REST and Telegram). Each persona is a structured 5-field definition:

```
System Prompt · Prompt Rules · Behavior · Response Style · Constraints
```

- 15 built-in presets: default, developer, architect, critic, devils-advocate, teacher, researcher, minimal, explain, analyst, jarvis, friday, ultron, edith, vision — plus `custom`.
- Film-inspired presets: **J.A.R.V.I.S.** (composed strategic ops), **F.R.I.D.A.Y.** (fast tactical co-pilot), **ULTRON** (ruthless architecture), **E.D.I.T.H.** (clinical HUD), and **V.I.S.I.O.N.** (composite of all four; intentionally denser and token-heavier).
- `/persona <preset>` switches; `/persona <any free text>` sets a **custom** persona.
- The persona text is injected into every prompt the Context Engine assembles.
- `/persona` shows the active persona; `/setup` lets you pick one during onboarding.

---

### Skills

Reusable, named instruction sets the assistant can invoke on demand.

- `/skill-maker name :: instructions` creates a skill in one line, or run it with no args for a guided (name → prompt → confirm) wizard.
- Invoke with `/<skill-name> <input>`; the skill's instructions are injected into the prompt automatically.
- `/list-skills`, `/export-skill <name>`, `/import-skill <json>`, `/<name> delete` for full lifecycle management.
- Active skills auto-load into the Prompt Builder. `/list-skills` is the discovery surface.

---

### Prompt Builder & Context Engine

The **`ContextEngine`** (live module: `backend/context/`) selects only what is relevant per request — recent conversation, long-term memory, Project memory from Git Learning, and the active persona + skills — and assembles it through the **`PromptBuilder`**. `/compact` summarizes a long session to reclaim context budget.

---

### Unified Runtime

There is exactly **one** runtime entry point: `backend.api.handle_message(text, user_id, conversation_id)`. REST (`/api/chat`) and Telegram (long-polling bot) both delegate to it — no interface owns AI logic, so behavior is guaranteed identical everywhere.

---

### Command Reference

All commands work identically from REST (`/api/chat`) and Telegram. Full syntax and examples: [Docs/COMMANDS.md](./Docs/COMMANDS.md).

| Command | Purpose |
|---|---|
| `/setup` | In-chat setup: personality → provider → API key → model |
| `/claim <code>` | Claim ownership when `ATHENA_SETUP_CODE` is set |
| `/start` | Setup when unconfigured, otherwise help |
| `/provider <name>` | Switch active provider |
| `/model <name>` | Switch active model |
| `/auto` | Toggle Auto Router (cost/capability/health-based selection) |
| `/persona` | Show current persona |
| `/persona <preset|text>` | Switch preset or set a custom persona |
| `/compact` | Summarize the session to reclaim context |
| `/skill-maker [name :: prompt]` | Create a skill (guided wizard if no args) |
| `/list-skills` | List all skills |
| `/<skill> <input>` | Run a skill |
| `/<skill> delete` | Delete a skill |
| `/export-skill <name>` | Export a skill as JSON |
| `/import-skill <json>` | Import a skill from JSON |

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend language | Python 3.13 |
| HTTP server | FastAPI + Uvicorn |
| Database | SQLite via aiosqlite |
| HTTP client | httpx (async) |
| Retry logic | tenacity |
| Secrets store | keyring (OS keyring) + python-dotenv (.env fallback) |
| System info | psutil |
| Interfaces | Telegram bot + REST/JSON |
| Deployment | Render (render.yaml included) |

---

## Installation

### Prerequisites

- Python 3.13
- pip

### Local setup

```bash
# 1. Clone the repo
git clone https://github.com/Ashutosh3021/Primus athena
cd athena

# 2. Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS / Linux

# 3. Install dependencies
pip install -r requirements.txt

# 4. Set your provider secret
#    Option A — .env file (server / headless)
echo PROVIDER_OLLAMA_API_KEY=not-required > .env

#    Option B — OS keyring (desktop)
python -c "import keyring; keyring.set_password('athena', 'provider.ollama.api_key', 'not-required')"

# 5. Bootstrap the Telegram bot token (one time)
python scripts/bootstrap.py
#    Validates via getMe, writes .secrets.env, enables Telegram.
#    Alternative: set MESSAGING_TELEGRAM_BOT_TOKEN and Telegram auto-enables.

# 6. Start the backend
python main.py
# Server starts at http://localhost:8000

# 7. Configure in Telegram
#    Send /start, then /setup (personality → provider → API key → model)
```

### Render deployment

```bash
# Push to GitHub, then connect to render.com
# render.yaml is already configured — no manual setup needed
# Add your secret env vars in the Render dashboard (see Docs/ENV_VARS.md)
```

Full instructions: [Docs/DEPLOY.md](./Docs/DEPLOY.md)

---

## Project Structure

```
athena/
├── main.py                     # Entry point — starts uvicorn
├── config.json                 # Runtime configuration (no secrets)
├── requirements.txt            # Pinned dependencies
├── render.yaml                 # Render deployment config
├── runtime.txt                 # Python 3.13
│
├── backend/
│   ├── server.py               # FastAPI HTTP server (integration layer)
│   ├── startup.py              # Async startup / shutdown sequence
│   ├── config.py               # config.json loader and validator
│   ├── constants.py            # Paths, version, log stream names
│   ├── secrets.py              # Secret resolution (keyring → .env)
│   ├── validators.py           # Config validation rules
│   ├── exceptions.py           # Custom exception hierarchy
│   ├── helpers.py              # Signal handler setup
│   ├── logger.py               # Structured JSON logging with redaction
│   ├── health.py               # Health checker
│   ├── diagnostics.py          # Startup diagnostics and system info
│   ├── metrics.py              # Counters, gauges, timers
│   ├── recovery.py             # Circuit breaker and retry logic
│   │
│   ├── api/                    # Internal service layer + unified handle_message dispatcher
│   ├── db/                     # SQLite schema + async stores
│   ├── context/                # LIVE Context engine + prompt builder (relevance selection)
│   ├── memory/                 # LEGACY context engine (superseded by backend/context/)
│   ├── providers/              # One file per AI provider + ProviderManager
│   ├── router/                 # AIRouter + AutoRouter (capability/health/cost selection)
│   ├── messaging/              # One file per platform (Telegram implemented)
│   ├── tools/                  # Tool interface + web search
│   ├── desktop/                # Desktop connector + local tools + automation engine
│   ├── jobs/                   # Job manager + worker loop + notifications
│   ├── context_engine/         # Scheduler (cron) + notification engine
│   ├── git-learning/           # Repo → structured summary extraction + job registration
│   ├── persona.py               # Global persona presets + active persona state
│   ├── skills.py               # SkillManager (create/invoke/import/export/delete)
│   ├── onboarding.py           # In-chat /setup state machine
│   └── owner.py                # Ownership + setup gating (/claim)
│
├── scripts/
│   └── bootstrap.py            # One-time Telegram token bootstrap (getMe + store)
│
├── Docs/
│   ├── ARCHITECTURE.md         # System design
│   ├── ROADMAP.md              # Build sequence and milestones
│   ├── DEPLOY.md               # Deployment instructions
│   ├── ENV_VARS.md             # Environment variable reference
│   ├── API.md                  # HTTP API reference
│   └── COMMANDS.md             # Slash-command reference
│
└── test/
    ├── verify_project.py       # 212-check project verification script
    ├── test_commands.py        # Unified-runtime + command behavior checks
    ├── test_onboarding.py      # In-chat setup + owner gate
    ├── test_token_bootstrap.py # Env-var token auto-enable
    ├── test_context_engine.py
    ├── test_lifecycle.py       # Module lifecycle + startup state machine
    ├── test_ai_core.py
    └── test_stabilization.py   # v1.3.1 stabilization suite
```

---

## Verification

Run the full project verification at any time:

```bash
python test/verify_project.py
```

```
✓ All checks passed. Project is production-ready.
```

Checks cover: folder structure, all Python imports, config validity, provider registry, messaging platforms, tool registry, memory and database, jobs and scheduler, desktop agent, health/metrics/diagnostics/recovery, every HTTP endpoint (including `/api/dashboard`, `/api/onboarding/*`, `/api/git-learning/*`, `/api/automation/*`, `/api/personas`, `/api/skills`), database initialisation, deployment files, code quality (no TODOs, no hardcoded keys), git-learning module, and automation engine.

---

## Roadmap

| Phase | Status | Description |
|---|---|---|
| 0 — Scaffolding | ✅ Complete | Repo structure, secrets, logging, DB schema |
| 1 — AI Routing | ✅ Complete | 8-provider registry behind a single interface |
| 2 — Backend Core | ✅ Complete | Boot sequence, error recovery, graceful shutdown |
| 3 — Memory | ✅ Complete | SQLite-backed short-term + long-term memory |
| 4 — Tool System | ✅ Complete | Self-registering tool registry, 7 built-in tools |
| 5 — Messaging | ✅ Complete | Telegram integration, normalization layer |
| 6 — In-chat Setup | ✅ Complete | `/setup` flow, owner gate, token bootstrap |
| 7 — Production Quality | ✅ Complete | Health, metrics, diagnostics, recovery, HTTP API |
| 8 — Git Learning | ✅ Complete | Repo → structured memory extraction, job registration |
| 9 — Context Engine | ✅ Complete | Relevance selection + Prompt Builder + `/compact` |
| 10 — Desktop Agent + Automation | ✅ Complete | Local tools, multi-step workflows, template vars |
| 11 — Multi-Provider Manager | ✅ Complete (v1.3.0) | `ProviderManager`, `/provider` `/model` `/auto` |
| 12 — Global Persona | ✅ Complete (v1.3.0) | 5-field presets, custom persona, `/persona` |
| 13 — Skills System | ✅ Complete (v1.3.0) | `SkillManager`, `/skill-maker` |
| 14 — Unified Runtime | ✅ Complete (v1.3.1) | `handle_message` dispatcher, Telegram + REST |
| 11a — More Platforms | 🔜 Planned | Discord, WhatsApp, Email, Google Chat, SMS |
| 12a — Browser Automation | 🔜 Planned | Headless browsing as a first-class tool |
| 13a — Desktop Agent Auth | 🔜 Planned | Device pairing and token-scoped tool access |

---

## License

MIT
