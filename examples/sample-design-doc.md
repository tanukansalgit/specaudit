# Design Doc: Rate-Limiting Service

**Status**: Draft
**Last updated**: 2026-05-01

> Sample document used to demonstrate SpecAudit. Contains deliberate gaps - see
> [`single-agent-vs-specaudit.md`](single-agent-vs-specaudit.md) for what the tool
> finds when run against it.

---

## Overview

We will build a centralized rate-limiting service to protect our APIs from abuse and ensure fair resource usage across clients.

## Goals

- Prevent individual clients from overwhelming backend services
- Support per-client rate limits configurable per API endpoint
- Add minimal latency to the request path (target: < 5ms p99)

## Non-Goals

- This service will not handle authentication or authorization
- Billing or quota enforcement is out of scope

## Design

### Architecture

The rate-limiting service will sit in front of all API endpoints as a sidecar. Each request will call the rate limiter before reaching the backend.

We will use a token bucket algorithm with a Redis backend for shared state across instances.

### API

The service exposes a single gRPC endpoint:

```
CheckRateLimit(client_id: string, endpoint: string) -> (allowed: bool)
```

### Configuration

Limits are configured per client and endpoint in a YAML file loaded at startup.

```yaml
limits:
  default: 100/minute
  client_abc: 1000/minute
```

### Failure Handling

If Redis is unavailable, the service will fail open (allow all requests) to avoid blocking production traffic.

## Rollout Plan

We will deploy to staging first, then gradually roll out to production.
