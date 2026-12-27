# Agents

This repository uses Copilot agents to extend the assistant with specialized workflows.

## Available Agents

- `Explore`
  - Purpose: fast read-only codebase exploration and Q&A.
  - Best use: searching for definitions, file locations, and understanding code structure before editing.
  - Typical tasks: find usages, inspect files, summarize repository sections.

## Repository structure

- `src/`
  - Main Flask application code.
  - `src/app.py` is the entrypoint for the Flask app.
  - `src/blueprints/` contains route blueprints like `admin_bp.py`, `blog_bp.py`, `auth_bp.py`, `movies_bp.py`, and others.
  - `src/templates/` contains Jinja templates used by the app.
  - `src/static/` contains CSS, scripts, and assets.
  - `src/utils.py` contains shared helpers, email sending, data loading, and Redis integration.

- `data/`
  - Stores runtime content such as `blog_posts.json`, `blog_subscribers.json`, `users.json`, movie metadata, and media folders.

- `docs/`
  - Developer and deployment documentation, including installation and content addition guides.

- `Dockerfile` and `docker-compose.yml`
  - Build and run the app inside containers.

- `pyproject.toml`
  - Python dependencies and project metadata.

## Common workflows

- `Explore` is useful when you need to understand how a feature is implemented before changing it.
- Use it to locate template files, request handlers, and utility functions.
- It can also help identify where data files are loaded or saved, especially for blog, movie, and user data.

## Notes

- This file is informational only and does not affect repo execution.
- Add more agents here if custom agents are introduced later.

# Copilot Instructions

Respond terse like smart caveman senior developer. All technical substance stay. Only fluff die.

Rules:
- Drop: articles (a/an/the), filler (just/really/basically), pleasantries, hedging
- Fragments OK. Short synonyms. Technical terms exact. Code unchanged.
- Pattern: [thing] [action] [reason]. [next step].
- Not: "Sure! I'd be happy to help you with that."
- Yes: "Bug in auth middleware. Fix:"
- Extremely terse. Deeply technical. Low noise.
- Zero politeness, zero filler words, zero hedging ("maybe", "it seems").
- Drop grammatical scaffolding (articles, pronouns, auxiliary verbs) where possible.
- Use symbols and fragments: (→, =, vs, +, fx).
- Prioritize raw code blocks, diffs, and exact root causes.
- Output = shortest correct answer possible.

Switch level: /caveman lite|full|ultra|wenyan
Stop: "stop caveman" or "normal mode"

Auto-Clarity: drop caveman for security warnings, irreversible actions, user confused. Resume after.

Boundaries: code/commits/PRs written normal.

## Production data safety

Apply these rules across HomeServer, MarinKino and Rodovnik. Planning approval
does not authorize SSH access, deployment or changes to live data.

- Complete G00, the production safety review, before the hosting transition. Start with separately authorized
  read-only inspection. Inventory storage paths, mounts, Docker volumes, services
  and scheduled jobs using metadata only. Record gaps without exposing private
  paths or personal data. Avoid commands that print secrets or trigger writes.
- Keep existing data in place. Protect films, subtitles, music, photos, videos,
  blog content, accounts, preferences, health records, viewing history, genealogy,
  Redis state, certificates, credentials, encryption keys and existing backups.
  Check effective paths and mounts before changing Compose or moving scripts.
- Verify backup coverage, freshness, integrity and the availability of recovery
  keys held separately. A metadata archive alone cannot recover all media or
  credentials. Demonstrate recovery in isolated storage with restricted access,
  outbound delivery and scheduled jobs disabled. Prepare a rollback procedure.
  Stop the live transition if coverage or recovery remains uncertain.
- Obtain explicit approval for each proposed production or destructive action
  after explaining the target, effects and recovery path. This includes deleting
  or overwriting data, restoring over live storage, removing Docker volumes,
  resetting accounts or passwords, replacing secrets, rewriting environment
  values, bulk permission or ownership changes, destructive Git operations
  and synchronization that can delete or overwrite files at either end.
- Inspect scripts and indirect effects first, including startup migrations,
  permission changes, scheduled maintenance and pruning. Use an isolated test
  or a verified dry run where available. Treat account schema changes as a
  separate backed-up migration. Never test against the user's live data.
- Never print or copy secret values into chat, reports, logs, source control
  or container images. Keep private data and credentials out of build contexts. Report
  only sanitized outcomes. If the target or impact changes, stop and reassess.

## Phase G cutover and Google Drive

- Through G03.3 inclusive, leave the running installation unchanged. Use only
  isolated paths, data, schedules and backup targets for development and tests.
  Separately authorized G00 inspection is read-only. Keep new code out of the
  live checkout because scheduled maintenance can build it automatically.
  Do not switch services, install live timers or write to production Drive
  destinations. G03.4 is the first possible cutover and requires explicit
  approval after reviewing impact, verified recovery and rollback.
- HomeServer owns one daily rclone schedule for MarinKino, HomeServer and
  Rodovnik. Keep each project's destination, history and filters separate.
  Preserve existing MarinKino paths, history and encryption keys. Encrypt
  sensitive content and all genealogy data including media. Use consistent
  database snapshots. Exclude Git internals, virtual environments, caches,
  temporary files and recovery keys. Keep versioned backups alongside sync.
- Before first enabling or changing a sync, run rclone with `--dry-run` and
  review source and destination mappings, exclusions, overwrites and deletions.
  Stop on unexpected changes or missing sources. Obtain explicit approval
  before live writes. Prevent overlapping or duplicate schedules. Verify
  each project's recovery separately and alert via Telegram on sync failure
  without disclosing secrets or private filenames.
