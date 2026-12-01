# ATHENA Error Log & Production Issues Tracker

Comprehensive audit of bugs, issues, potential fallbacks, and production risks identified across the ATHENA codebase. This document serves as a debugging tracker for production deployment.

---

## 1. Critical Issues (Production Blocking)

### 1.1 Secret Resolution Failure for Ollama Provider
**Issue:** Ollama provider requires `secret_ref` but Ollama runs locally with no API key needed.
**Where:** `backend/providers/ollama.py:22`, `backend/providers/manager.py:37-38`, `backend/config.py:146-156`
**How to fix:** 
- The `_default_secret_ref` function in `manager.py` already returns `None` for Ollama
- But `load_config` in `config.py` still assigns `secret_ref: legacy.get("secret_ref")` from legacy config which may be missing
- Fix: Ensure Ollama config explicitly sets `secret_ref: null` in both legacy and new provider map
- Add validation in `validate_providers_map` to allow empty `secret_ref` for Ollama

### 1.2 Database Locking on Windows (Concurrent Access)
**Issue:** SQLite database locked when multiple processes attempt access simultaneously.
**Where:** `backend/db/__init__.py:30` (DB_PATH), `backend/startup.py:84` (init_db), `logs/errors.log` line 59, 60
**How to fix:**
- Use WAL mode: `PRAGMA journal_mode=WAL;` in init_db
- Add connection pooling with `aiosqlite` connection sharing
- Implement file-based lock using `portalocker` or similar for cross-process coordination
- Ensure single-process deployment on Render (already handled by single web service)

### 1.3 Filesystem Tool Path Handling on Windows
**Issue:** `os.makedirs(os.path.dirname(path))` fails when path is relative with no directory component (empty string).
**Where:** `backend/desktop/tools.py:84-86` (line 84-86 in write operation)
**How to fix:**
```python
dirname = os.path.dirname(path)
if dirname:  # Already fixed in current code!
    os.makedirs(dirname, exist_ok=True)
```
- Current code has the fix but logs show it was failing - verify the deployed version has this fix
- Add path normalization: `path = os.path.normpath(path)` before operations

### 1.4 Telegram Bot Token Not Configured - Startup Warnings
**Issue:** Multiple startup warnings for missing Telegram bot token and OpenAI API key.
**Where:** `logs/errors.log` lines 203-205, 221-222, 235-237, 253-254, 267-268, 285-286
**How to fix:**
- This is expected behavior for first-time deploy - WAITING_FOR_CONFIG state is correct
- But logs show WARNING level - should be INFO level since it's expected
- In `backend/api/__init__.py:134-138`, change `logger.warning` to `logger.info` for SecretNotFoundError

---

## 2. High Severity Issues

### 2.1 Context Engine - Duplicate Memory Systems
**Issue:** Two parallel context/memory implementations exist: `backend/memory/` (legacy) and `backend/context/` (live). Both write to same `memories` table.
**Where:** `backend/memory/context_engine.py`, `backend/context/engine.py`, `Docs/ARCHITECTURE.md:438-440`
**How to fix:**
- Remove `backend/memory/` entirely (marked for v1.4.0 removal)
- Update all imports to use `backend.context`
- Run migration to consolidate any data differences
- Update `verify_project.py` to use new context engine

### 2.2 Auto Router - Hardcoded Model Names
**Issue:** Routing table uses specific model names that may become outdated.
**Where:** `backend/router/auto_router.py:81-138` (_ROUTING_TABLE)
**How to fix:**
- Move model preferences to provider catalog (`backend/providers/models_catalog.py`)
- Use capability-based routing instead of hardcoded model names
- Allow dynamic model discovery via provider APIs
- Add config option to override routing preferences

### 2.3 Provider Manager - No Health Checks Before Routing
**Issue:** ProviderManager routes to providers without verifying they're actually healthy/responding.
**Where:** `backend/providers/manager.py:145-168` (build_provider), `backend/router/auto_router.py:174-203` (select)
**How to fix:**
- Add `health_check()` method to BaseProvider interface
- Implement circuit breaker pattern in ProviderManager
- Cache health status with TTL (e.g., 30 seconds)
- Fall back to next provider in chain on health check failure

### 2.4 Skill System - No Validation on Import
**Issue:** Importing skills via `/import-skill` doesn't validate the skill structure thoroughly.
**Where:** `backend/skills.py:141-159` (import_skill), `backend/api/__init__.py:1190-1207` (import_skill_endpoint)
**How to fix:**
- Add schema validation for imported skill JSON
- Verify required fields: name, prompt
- Sanitize skill name (already done in `_normalise_name`)
- Reject skills with malicious prompts (prompt injection)

### 2.5 Telegram Polling - No Rate Limit Handling
**Issue:** Telegram API rate limits (30 messages/second) not handled; could get bot banned.
**Where:** `backend/messaging/telegram.py:61-105` (_get_updates), `backend/messaging/telegram.py:283-318` (send_message)
**How to fix:**
- Implement rate limiter (token bucket) for sendMessage
- Handle 429 responses with Retry-After header
- Add exponential backoff for polling on rate limit
- Queue outgoing messages with priority

---

## 3. Medium Severity Issues

### 3.1 Configuration - No Hot Reload for Most Settings
**Issue:** Config changes via `/api/config/apply` only re-initialize modules but some settings require restart.
**Where:** `backend/server.py:483-570` (apply_config), `backend/config.py:219-275` (save_provider_runtime_state)
**How to fix:**
- Document which settings support hot-reload vs require restart
- Add `/api/config/reload` endpoint that does full re-initialization
- Consider using `watchfiles` for automatic config reload in dev mode

### 3.2 Context Engine - Budget Estimation Inaccuracy
**Issue:** Token estimation uses rough `len(text) // 4` which varies significantly by model.
**Where:** `backend/context/budget.py:15-19` (estimate_tokens)
**How to fix:**
- Use tiktoken for accurate token counting per model
- Cache tokenizer per model to avoid repeated loads
- Add model-specific estimation in ContextBudget
- Allow provider to report actual token usage for calibration

### 3.3 Job System - No Distributed Locking
**Issue:** Multiple ATHENA instances could process the same job simultaneously.
**Where:** `backend/jobs/__init__.py:148-158` (_worker_loop), `backend/db/__init__.py:321-352` (get_pending)
**How to fix:**
- Add `locked_by` and `locked_at` columns to jobs table
- Use `SELECT ... FOR UPDATE SKIP LOCKED` pattern (requires PostgreSQL) or implement advisory locks
- For SQLite: use `INSERT INTO job_locks` with UNIQUE constraint as distributed lock
- Release lock on completion/failure/timeout

### 3.4 Scheduler - Cron Parsing Limited
**Issue:** Custom cron parser doesn't support standard cron expressions (ranges, steps, lists).
**Where:** `backend/context_engine/__init__.py:64-92` (_parse_cron)
**How to fix:**
- Use `croniter` library for proper cron parsing
- Support full cron syntax: `*/5`, `1-5`, `MON-FRI`, etc.
- Add validation endpoint for cron expressions
- Store parsed next_run as timezone-aware datetime

### 3.5 Desktop Tools - No Sandbox/Isolation
**Issue:** Terminal, Python, Docker tools execute arbitrary code with full user privileges.
**Where:** `backend/desktop/tools.py:24-57` (TerminalTool), `backend/desktop/tools.py:124-150` (PythonTool), `backend/desktop/tools.py:241-268` (DockerTool)
**How to fix:**
- Add allowlist/denylist for commands (configurable)
- Run tools in containers or restricted users (future)
- Add audit logging for all tool executions
- Implement timeout enforcement (partially done)
- Add resource limits (CPU, memory) via `resource` module

### 3.6 Secrets Management - No Rotation/Expiry
**Issue:** Secrets stored in `.secrets.env` never expire; no rotation mechanism.
**Where:** `backend/secrets.py:68-92` (_write_secrets_file), `backend/secrets.py:95-128` (get_secret)
**How to fix:**
- Add `secret_metadata` table with created_at, expires_at, rotation_policy
- Implement secret rotation reminders/notifications
- Support multiple versions of same secret for zero-downtime rotation
- Encrypt secrets at rest (age/sops) for production

### 3.7 Metrics - In-Memory Only (Lost on Restart)
**Issue:** MetricsRegistry stores everything in memory; counters reset on restart.
**Where:** `backend/metrics.py:30-162` (MetricsRegistry), `backend/server.py:1286-1368` (dashboard_metrics)
**How to fix:**
- Persist counters to SQLite periodically (every 60s)
- Use `backend/db/__init__.py` pattern for metric storage
- Add `metrics` table with name, labels, value, timestamp
- On startup, restore last known values from DB

### 3.8 Health Checks - Too Basic
**Issue:** Health checks only verify database; no checks for providers, messaging, disk space.
**Where:** `backend/health.py:40-132` (HealthChecker), `backend/server.py:252-281` (health endpoint)
**How to fix:**
- Add provider connectivity check (lightweight)
- Add disk space check (>10% free)
- Add memory usage check (<90%)
- Add messaging platform connectivity check
- Make health check results cached (5s TTL) to avoid overhead

---

## 4. Low Severity / Technical Debt

### 4.1 Logging - Inconsistent Levels
**Issue:** Some expected conditions logged as WARNING (missing secrets) instead of INFO.
**Where:** `backend/api/__init__.py:134-138`, `backend/api/__init__.py:243-247`, `backend/api/__init__.py:250-255`
**How to fix:**
- Standardize: ERROR for failures, WARNING for unexpected but handled, INFO for expected state changes
- Missing secrets on first deploy = INFO
- Unexpected keyring I/O errors = WARNING

### 4.2 Provider Capabilities - Static, Not Discovered
**Issue:** Capabilities hardcoded per provider; doesn't adapt to model changes.
**Where:** `backend/providers/openrouter.py:19-25`, `backend/providers/openai.py:19-25`, `backend/providers/gemini.py:60-66`
**How to fix:**
- Add dynamic capability discovery via provider API
- Cache capabilities with model-specific granularity
- Allow manual override in config

### 4.3 Auto Router - Classification Too Simple
**Issue:** Keyword-based classification misses context; no ML fallback.
**Where:** `backend/router/auto_router.py:150-170` (classify)
**How to fix:**
- Add embedding-based classification (sentence-transformers)
- Allow user feedback to improve classification
- Cache classification results per conversation context

### 4.4 Context Engine - No Semantic Search
**Issue:** Memory retrieval uses exact key matching + simple keyword filtering.
**Where:** `backend/context/store.py:70-110` (get, get_all), `backend/context/prompt_builder.py:143-163` (filter_entries)
**How to fix:**
- Add vector embeddings for memory entries
- Use SQLite vec extension or separate vector DB (chroma, pgvector)
- Implement semantic search in `get_all` with query embedding

### 4.5 Git Learning - No Incremental Updates
**Issue:** Full repo scan on every run; no incremental detection.
**Where:** `backend/git-learning/__init__.py:148-170` (learn), `backend/git-learning/__init__.py:343-357` (_walk_repo)
**How to fix:**
- Track last scan commit hash; only process new commits
- Use `git diff --name-only` for changed files
- Update only affected memory entries

### 4.6 Error Handling - Inconsistent Exception Types
**Issue:** Mix of custom exceptions and generic Exception; some caught too broadly.
**Where:** Multiple files (e.g., `backend/api/__init__.py:146-154`, `backend/trigger.py:352-362`)
**How to fix:**
- Define clear exception hierarchy
- Catch specific exceptions; avoid bare `except Exception`
- Add error codes for programmatic handling

### 4.7 Type Hints - Incomplete
**Issue:** Many functions missing type hints; some use `Any` excessively.
**Where:** Throughout codebase (e.g., `backend/api/__init__.py`, `backend/context/engine.py`)
**How to fix:**
- Run `mypy` in CI
- Add type hints incrementally
- Use `TypedDict` for config dicts

### 4.8 Tests - Limited Coverage
**Issue:** Tests only cover happy paths; no integration tests with real providers.
**Where:** `test/test_commands.py`, `test/test_phase*.py`
**How to fix:**
- Add pytest fixtures for mocked providers
- Add integration tests with test API keys
- Add property-based testing for routing logic
- Test failure scenarios (network errors, rate limits, invalid responses)

---

## 5. Potential Production Fallbacks & Mitigations

### 5.1 Render Free Tier Sleep
**Risk:** Service spins down after 15 min inactivity.
**Current Mitigation:** `backend/trigger.py` keepalive pings `/health` every 14 min.
**Gaps:**
- Keepalive only works if process is running
- Cold start adds ~10-30s latency
- No mitigation for database connection pool exhaustion on wake
**Improvements:**
- Pre-warm connections on startup
- Use Render's paid tier for production
- Implement request queue during cold start

### 5.2 Provider API Outages
**Risk:** OpenRouter, OpenAI, Anthropic, etc. experience downtime.
**Current Mitigation:** Auto router fallback chain; retry logic in providers (tenacity).
**Gaps:**
- No circuit breaker per provider (added in recovery.py but not integrated)
- No user-facing degradation notice
- Fallback chain static, not adaptive
**Improvements:**
- Integrate `RecoveryManager` circuit breakers with `ProviderManager`
- Show provider status in `/api/status`
- Allow manual provider disable/enable without config change

### 5.3 SQLite Corruption / Locking
**Risk:** SQLite database corruption under load or unclean shutdown.
**Current Mitigation:** WAL mode not enabled; atomic writes for config.
**Gaps:**
- No backup strategy
- No integrity checks
- Single point of failure
**Improvements:**
- Enable WAL mode + synchronous=NORMAL
- Daily backup to persistent disk (Render disk survives)
- Periodic `PRAGMA integrity_check`
- Consider PostgreSQL for production scale

### 5.4 Secret Leakage in Logs
**Risk:** API keys, tokens accidentally logged.
**Current Mitigation:** Logger redacts registered secrets (`backend/logger.py:19-54`).
**Gaps:**
- Secrets only redacted if `register_secret()` called
- Some providers may log full request/response
- `.secrets.env` file could be committed
**Improvements:**
- Auto-register secrets when resolved in `get_secret()`
- Add pre-commit hook to block `.secrets.env`
- Audit all log calls for potential secret exposure

### 5.5 Memory Growth Unbounded
**Risk:** Conversation history, memory entries grow indefinitely.
**Current Mitigation:** Context Engine auto-pruning at 85% budget.
**Gaps:**
- Pruning only affects active session, not long-term memory
- No TTL for memory entries
- Compact summaries accumulate
**Improvements:**
- Add configurable TTL per memory layer
- Limit compact memory entries (e.g., last 50)
- Add manual cleanup endpoints

### 5.6 WebSocket / Streaming Not Implemented
**Risk:** No real-time streaming for chat responses; polling only.
**Current Mitigation:** `chat_stream` endpoint exists but not used by frontends.
**Gaps:**
- Telegram uses long-polling (OK)
- Dashboard/REST use request-response
- No Server-Sent Events or WebSocket support
**Improvements:**
- Add SSE endpoint for Dashboard streaming
- Implement WebSocket for real-time updates
- Use streaming for long responses

---

## 6. Security Concerns

### 6.1 Path Traversal in Filesystem Tool
**Risk:** `filesystem` tool allows arbitrary path read/write.
**Where:** `backend/desktop/tools.py:71-111`
**Mitigation:** `allowed_paths` config restricts base directory.
**Gap:** Path normalization bypass possible (`../../etc/passwd`).
**Fix:** Resolve absolute path, verify within allowed_paths using `os.path.commonpath`

### 6.2 Command Injection in Terminal Tool
**Risk:** `terminal` tool executes shell commands with user input.
**Where:** `backend/desktop/tools.py:24-57` (uses `create_subprocess_shell`)
**Mitigation:** Only enabled when desktop terminal tool configured.
**Fix:** Use `create_subprocess_exec` with argument list; validate/sanitize commands

### 6.3 Prompt Injection via Skills/Memory
**Risk:** User-controlled content in skills/memory injected into system prompt.
**Where:** `backend/skills.py`, `backend/context/engine.py:180-231` (build_prompt)
**Mitigation:** Skills require explicit creation; memory requires write access.
**Fix:** Sanitize memory/skill content; use delimiter-based injection; limit instruction length

### 6.4 CORS Misconfiguration
**Risk:** `allow_origins=["*"]` allows any origin to call API.
**Where:** `backend/server.py:145-151`
**Fix:** Restrict to known frontend origins; support wildcard only in dev

### 6.5 No Authentication on API Endpoints
**Risk:** All API endpoints public; no auth for config/secrets/chat.
**Where:** `backend/server.py` (all endpoints)
**Mitigation:** Intended for single-user personal deployment.
**Fix:** Add optional JWT/API key auth; enable by default in production config

---

## 7. Scalability Limits

| Component | Current Limit | Bottleneck | Solution |
|-----------|---------------|------------|----------|
| SQLite DB | ~100k rows | Write contention, no horizontal scale | PostgreSQL |
| In-memory metrics | Process lifetime | Lost on restart, no aggregation | Prometheus + persistent storage |
| Single process | 1 CPU core | Python GIL, async IO bound | Worker processes + Redis queue |
| Telegram polling | 30 req/s | Telegram API limit | Webhooks (requires public HTTPS) |
| Context window | 128k tokens | Model limit | RAG + semantic search |
| Memory entries | Unbounded | RAM + DB size | TTL + archival |

---

## 8. Immediate Action Items (Before Production)

### Priority 1 (Must Fix)
1. [ ] Enable SQLite WAL mode in `init_db()`
2. [ ] Fix log levels for expected missing secrets (WARNING → INFO)
3. [ ] Add path traversal protection in filesystem tool
4. [ ] Restrict CORS origins to configured frontend URLs
5. [ ] Add command injection protection in terminal tool
6. [ ] Verify Ollama secret_ref handling in config loading

### Priority 2 (Should Fix)
7. [ ] Integrate RecoveryManager circuit breakers with ProviderManager
8. [ ] Persist metrics to SQLite periodically
9. [ ] Add health checks for providers, disk, memory
10. [ ] Implement rate limiting for Telegram sendMessage
11. [ ] Add distributed locking for job processing
12. [ ] Use croniter for proper cron parsing

### Priority 3 (Nice to Have)
13. [ ] Remove legacy `backend/memory/` module
14. [ ] Add semantic search to Context Engine
15. [ ] Implement secret rotation/expiry
16. [ ] Add authentication to API endpoints
17. [ ] Improve auto-router classification
18. [ ] Add integration tests with real providers

---

## 9. Monitoring & Alerting Gaps

### Missing Metrics
- Provider latency percentiles (p50, p95, p99)
- Error rates by provider / endpoint
- Queue depths (jobs, messages, keepalive)
- Memory layer sizes and growth rate
- Secret resolution success/failure rate
- Config apply success/failure rate

### Missing Alerts
- Provider circuit breaker open
- Database integrity check failure
- Disk space < 20%
- Memory usage > 85%
- Telegram rate limit hit
- Keepalive loop stopped
- Job failure rate > 10%

---

## 10. Architecture Decisions to Revisit

1. **Single-process async vs multi-worker:** Current design assumes single process. For scale, need Redis-backed queues and shared state.

2. **SQLite vs PostgreSQL:** SQLite fine for personal use; PostgreSQL needed for multi-user, HA, or >100k rows.

3. **Polling vs Webhooks:** Telegram polling works but webhooks more efficient. Requires public HTTPS endpoint.

4. **In-process keepalive vs external:** Current keepalive runs in same process; external cron (Render cron jobs) more reliable.

5. **Config file vs database:** Config in JSON file works for single instance; database needed for multi-instance sync.

6. **Custom cron parser vs library:** Custom parser limited; `croniter` or `apscheduler` more robust.

---

*Last updated: 2026-07-24*
*Generated from comprehensive codebase audit of ATHENA v2*