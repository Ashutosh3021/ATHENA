# Command Reference

ATHENA accepts slash-commands from **every** interface — REST (`POST /api/chat`)
and Telegram (bot). All commands route through the single runtime
`backend.api.handle_message`, so behavior is identical everywhere.

> Commands that need no arguments (e.g. `/list-skills`) still work when sent as
> bare text. A normal message (no leading `/`) is treated as a chat turn.

---

## Setup

### `/setup`
Start the in-chat setup flow. Works from Telegram or REST.

```
/setup
1/4 Personality  -> choose a preset (or /custom)
2/4 Provider     -> choose a provider
3/4 API key      -> send the key (message is deleted after it is stored)
4/4 Model        -> choose a model
confirm          -> reply "yes" to apply
```

Use `/cancel` at any point to abort. `/start` runs the same flow only when
ATHENA is not yet configured; once configured it returns a short help message.

On Telegram, once setup completes, every message exchanged during the flow
(prompts and your replies) is deleted automatically; only the final
"Setup complete" summary remains.

Everyone who can message the bot can chat. Only the **owner** can run `/setup`
(shared provider/model/personality), unless `ATHENA_ALLOW_ALL_SETUP=true`.

> The Telegram bot token itself cannot be set from inside Telegram. Bootstrap it
> with either:
> - `MESSAGING_TELEGRAM_BOT_TOKEN` on the server (auto-enables Telegram), or
> - `python scripts/bootstrap.py` (validates via `getMe`, writes `.secrets.env`).

### `/claim <code>`
Claim ownership of ATHENA when `ATHENA_SETUP_CODE` is configured. The first
successful claim becomes the owner and can run `/setup`. With no owner and no
setup code, the first `/setup` claims ownership automatically (trust-on-first-use).

```
/claim 482913
→ ok: Ownership claimed. You can now run /setup.
```

---

## Provider & Model

### `/provider <name>`
Switch the active provider. Persisted atomically to `config.json`.

```
/provider openai
→ ok: provider switched to openai
/provider            (no arg)
→ error: usage hint, no change
```

### `/model <name>`
Switch the active model for the current provider. The catalog is a suggestion
list — any valid model ID is accepted, including new or provider-specific IDs
(e.g. `openai/gpt-5`). Invalid IDs are rejected with the suggested list.

```
/model gpt-4o
```

### `/auto`
Toggle the Auto Router. When enabled, ATHENA picks the best provider per request
by cost, capability, and recent health instead of using the manually selected
one.

```
/auto
→ ok: auto mode enabled/disabled
```

---

## Persona

### `/persona`
Show the currently active persona (preset name or `custom`).

### `/persona <preset>`
Switch to a built-in preset: `default`, `analyst`, `critic`, `tutor`, `coach`,
`pirate`, `assistant`, `researcher`.

```
/persona analyst
```

### `/persona <free text>`
Any non-preset text becomes a **custom persona** — it is stored as the custom
persona prompt and injected into every subsequent prompt.

```
/persona Act like a friendly, concise pirate
```

Persona architecture: see `Docs/ARCHITECTURE.md` §6a.

---

## Context

### `/compact`
Summarize the current conversation to reclaim context budget. Safe on an empty
session (returns a no-op result).

---

## Skills

### `/skill-maker [name :: instructions]`
Create a skill. With arguments, creates immediately. With **no** arguments,
launches a guided wizard (name → prompt → confirm).

```
/skill-maker greet :: Say hello warmly
/skill-maker            (wizard: name, then prompt, then Yes/No)
```

### `/list-skills`
List all skills, including which are active.

### `/<skill-name> <input>`
Invoke a skill. Its instructions are injected into the prompt automatically.

```
/greet friend
```

### `/<skill-name> delete`
Delete a skill.

```
/greet delete
```

### `/export-skill <name>`
Export a skill as JSON (for sharing / backup).

### `/import-skill <json>`
Import a skill from a JSON string.

```
/import-skill {"name":"gamma","prompt":"Be gamma.","active":false}
```

Skill architecture: see `Docs/ARCHITECTURE.md` §6b.

---

## Other

### `/cancel`
Cancel an in-progress conversational wizard (e.g. the `/skill-maker` wizard).
