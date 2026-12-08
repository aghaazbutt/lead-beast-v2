# LeadBeast

Personal, offer-first lead discovery and intelligence engine.

Built from the design docs in this repository:

- `LeadBeast — Product Feature Document v3.6.pdf`
- `LeadBeast — Developer Specification (Python) (2).pdf`
- `LeadBeast_Agentic_Free_Intelligence_Automation_System_v1.1.pdf`
- `LeadBeast UI Design.pdf`
- `info.md` (47-source registry index)

See `/home/aghaaz-shaheen/.claude/plans/i-want-to-build-humming-kite.md` for the full build plan.

## Quick start (local dev)

```bash
# Install Python 3.12 via uv and sync deps
uv sync

# Bring the stack up
docker compose up -d

# Run migrations and seed the 47-source registry
uv run leadbeast db migrate
uv run leadbeast seed

# Smoke test
uv run leadbeast health probe --all
curl http://localhost:8000/health
```

## Deployment

See `deploy/oracle_cloud_setup.md`.
