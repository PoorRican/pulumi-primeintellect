# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Pulumi Dynamic Provider (pure Python) for managing Prime Intellect GPU infrastructure: pods, network-attached disks, and SSH keys. Talks directly to the Prime Intellect REST API.

## Development Commands

```bash
# Install package in editable mode
pip install -e .

# Run examples (from example directory)
cd examples/pod-with-disk
pulumi up

# Set API key (recommended method)
pulumi config set --secret primeintellect:apiKey <YOUR_KEY>
```

No test suite exists. Test changes via the examples or by creating new Pulumi projects.

## Architecture

### Package Structure
- `src/pulumi_primeintellect/` - Main package
  - `config.py` - API key resolution (Pulumi config > `PRIMEINTELLECT_API_KEY` > `PRIME_API_KEY`)
  - `client.py` - HTTP client wrapper with polling support (`PrimeIntellectClient`, `PrimeIntellectApiError`)
  - `disk.py`, `pod.py`, `ssh_key.py` - Pulumi Dynamic Resource Providers

### Dynamic Provider Pattern
All resources implement Pulumi's Dynamic Provider interface:
- `check()` - Validate and normalize inputs
- `diff()` - Determine what changed (which fields force replacement vs patch)
- `create()` - POST to API, optionally poll until ACTIVE
- `read()` - GET current state, return None if 404
- `update()` - PATCH allowed fields, or read-only passthrough
- `delete()` - DELETE, ignore 404

### API Endpoints
- Disks: `POST/GET/PATCH/DELETE /api/v1/disks/{id}`
- Pods: `POST/GET/DELETE /api/v1/pods/{id}`, `GET /api/v1/pods/status` for connection info
- SSH Keys: `POST/GET/PATCH/DELETE /api/v1/ssh_keys/{id}`

### Key Behaviors
- **Pod updates force replacement** - API does not support in-place updates; all meaningful field changes (pod config, provider_type, team_id, disks) trigger replacement. The `update()` method exists only for no-op changes like credential rotation.
- **Disk updates** - Only `name` can be patched; other fields force replacement
- **SSH Key updates** - Only `set_primary` can be patched; `name`/`public_key` force replacement
- **Polling**: Pods default 3600s timeout, Disks default 1800s timeout, both 10s intervals
- **Provider types**: `"hyperstack"` or `"runpod"`

## API Authentication
Priority order:
1. Pulumi config: `primeintellect:apiKey`
2. Env var: `PRIMEINTELLECT_API_KEY`
3. Env var: `PRIME_API_KEY`

Base URL override: `PRIMEINTELLECT_BASE_URL` (default: `https://api.primeintellect.ai/api/v1`)
