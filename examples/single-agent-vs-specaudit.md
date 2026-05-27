# Single-Agent Review vs. SpecAudit - Side by Side

**Document under review**: [`sample-design-doc.md`](sample-design-doc.md) (Rate-Limiting Service)

This file shows the same document reviewed two ways. The gaps are identical. What changes is visibility.

---

## Single-Agent Review

**Prompt**: *"Review this design doc and find gaps."*

**Output** (representative of what a single-agent produces):

```
The document is a good starting point. Here are areas to consider improving:

1. The rollout plan could benefit from more detail - consider adding specific
   success metrics and rollback criteria for each stage.

2. Consider adding a monitoring and alerting section covering what metrics to
   track and what thresholds should trigger alerts.

3. The configuration system might benefit from supporting dynamic updates
   without requiring a restart.

4. More detail on failure handling would be helpful - for example, documenting
   what the SLA is during Redis unavailability.

5. Consider adding a section on observability - how operators will debug
   rate-limiting decisions in production.
```

**What this output tells the author**: vague. Every point is a suggestion. Nothing is marked as blocking implementation. The author could reasonably decide "we'll figure it out during implementation."

**What actually happens next**: engineers start building. They hit the gaps at the worst time - when they're trying to write code.

---

## SpecAudit - Same Document

**Command**: `specaudit examples/sample-design-doc.md --type design-doc`

The CLI runs a Skeptic/Advocate debate for up to 3 rounds (default), then writes `gaps.md` and `results.json`. The transcript below is from `gaps.md`.

---

### Executive Summary

```markdown
# SpecAudit - Specification gap analysis

**Document**: `sample-design-doc.md` | **Type**: `design-doc` | **Rounds**: 3

---

## Executive Summary

**VERDICT**: NOT READY - 100% gap rate

**Breakdown**: 3 unanswered blockers | 11 cannot answer | 1 partial | 0 answered

**Tag distribution**:
- BLOCKER: `###` (3 blocker tags, 3 unanswered)
- HIGH: `#####` (5 high, 5 unanswered)
- MEDIUM: `####` (4 medium, 4 unanswered)

**Author work to address all gaps**: ~4.6h (8 must-address + 4 nice-to-have). Rough estimate - blockers take longer than the math suggests because they need stakeholder alignment.

**Stopped**: Skeptic reports no remaining unexplored areas
```

### What to Fix (excerpt)

```markdown
### [BLOCKER] What happens when CheckRateLimit is called with a client_id that has no entry in the config? The example shows client_abc and a default key, but it's unspecified whether default applies to unknown clients or whether they're rejected.

**CANNOT ANSWER** - Document defines limits for 'client_abc' and a 'default' but does not specify whether 'default' applies to unknown clients or whether unknown clients are rejected.

*Evidence: Section 'Configuration', YAML example*


### [BLOCKER] When Redis recovers after a fail-open period, what happens to the token bucket state? Are requests that were allowed during the outage retroactively counted against the bucket?

**CANNOT ANSWER** - Document specifies fail-open behavior on Redis unavailability but does not address recovery semantics, retroactive counting, bucket reset, or transition back to enforcement.

*Evidence: Section 'Failure Handling'*


### [BLOCKER] CheckRateLimit returns allowed: bool. When the service is in fail-open mode it returns true for all requests. How does the caller distinguish 'allowed by rate limiter' from 'allowed because rate limiter is down'? Same return value, different meaning.

**CANNOT ANSWER** - The return type is a single boolean. The document does not describe how callers signal or detect degraded-mode operation.

*Evidence: Section 'API', signature line*


### [HIGH] If Redis is slow but not down, how long does CheckRateLimit wait before failing open? No timeout is specified.

**CANNOT ANSWER** - Document does not specify a timeout. 'Unavailable' is undefined - connection refused, timeout exceeded, slow response are all unclear.

*Evidence: Section 'Failure Handling'*


### [HIGH] Is rate limiting per (client_id, endpoint) pair, per client_id alone, or configurable? Config shows per-client but not per-endpoint structure.

**CANNOT ANSWER** - Key schema not specified. YAML shows per-client config but does not describe whether limits are enforced per endpoint, per client, or per (client, endpoint) pair.

*Evidence: Section 'Configuration'*


### [HIGH] The service is described as a sidecar. Is it deployed per-backend-instance with Redis as the shared coordination layer, or is it a shared service in front of all backends?

**PARTIALLY ANSWERED** - Document says 'sidecar', which implies per-instance deployment, but does not explicitly state this or whether the Redis backend is shared across instances. The coordination model is implicit.

*Evidence: Section 'Architecture'*


[... 6 more MEDIUM-tagged gaps including window type, malformed input, client_id spoofing, Redis cluster support ...]
```

### Debate Appendix (excerpt)

```markdown
## Debate Appendix

### Round Statistics

| Round | Answered | Partial | Cannot Answer | Context |
|-------|----------|---------|---------------|---------|
| 1 | 0 | 0 | 6 | 0 |
| 2 | 0 | 1 | 3 | 0 |
| 3 | 0 | 0 | 2 | 0 |
```

Each round drilled deeper: Round 1 found the BLOCKER trio (unknown client_id, Redis recovery, degraded-mode signaling). Round 2 followed up on the HIGH-impact unanswered details (timeout values, key schema, deployment topology). Round 3 surfaced the MEDIUM polishing questions (client_id spoofing, Redis Cluster support) before reporting `REMAINING: none`.

---

## What's Different

Single-agent review produced **suggestions** - things to "consider adding." SpecAudit produced **blockers** - things that will cause implementation to halt or produce wrong behavior.

The difference is not intelligence. The single-agent review knew that Redis recovery behavior matters. It just didn't mark it as a gap because it filled the gap implicitly - it assumed the author meant something reasonable.

The Advocate's constraint breaks that assumption. It cannot fill the gap because the document doesn't fill it. So the gap becomes visible.

Single-agent output often reads like approval to start. SpecAudit output lists concrete questions the document does not answer, grouped by severity, until the author closes them or the Skeptic reports no remaining areas.
