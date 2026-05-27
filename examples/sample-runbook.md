# Runbook: Payment Processing Backlog Recovery

**Owner**: Payments Platform Team
**Severity**: SEV-2 (default), SEV-1 if backlog exceeds 30 minutes

> Sample runbook used to demonstrate SpecAudit. Contains deliberate gaps - try
> `specaudit examples/sample-runbook.md` to see what the tool finds.

---

## When to use this runbook

Use this procedure when the `payment.processing.lag` alert fires, indicating that the payment processing queue has grown beyond normal levels.

## Pre-checks

Before running this runbook, confirm:

1. The alert is genuine (not a metrics-pipeline issue)
2. You have access to the `payments-prod` Kubernetes namespace
3. Slack channel `#payments-incidents` is open

## Recovery Steps

### Step 1: Identify the bottleneck

Run:

```
kubectl -n payments-prod get pods -l app=payment-worker
kubectl -n payments-prod logs -l app=payment-worker --tail=200
```

Look for repeated errors. If errors point to the downstream `ledger` service, jump to Step 4.

### Step 2: Scale up workers

Scale the worker deployment to handle the backlog:

```
kubectl -n payments-prod scale deployment/payment-worker --replicas=10
```

Wait until the queue starts draining. If it does not drain within 10 minutes, escalate.

### Step 3: Drain the dead-letter queue

If individual messages are failing, drain the DLQ:

```
./scripts/drain-dlq.sh
```

The script will move messages back into the main queue for reprocessing.

### Step 4: Coordinate with the Ledger team

Contact the Ledger team via `#ledger-oncall` if the bottleneck is downstream.

## Post-incident

After the backlog clears, scale workers back to the baseline of 3 replicas and file a post-mortem within 48 hours.
