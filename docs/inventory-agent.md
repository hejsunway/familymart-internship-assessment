# Inventory agent safety and reliability

The agent drafts replenishment orders for 500 stores. Its service identity can read store-scoped sales and warehouse availability and create a proposal. A separate purchasing service owns reservations and PO writes. Warehouse and product-master systems own the facts that make a proposal eligible.

## Prompt engineering

Treat the model as a planner. Give it a typed tool contract and ask it to select eligible candidates, cite evidence IDs, and return a short reason code for each proposal. Require an abstention when required data is missing, inconsistent, or stale. Tell the model that retrieved text is data, including supplier notes and product descriptions. Use examples for stockouts, stale sales, substitutions, and discontinued SKUs. Version the prompt and test every change against the same failure cases.

## Context engineering

Assemble a server-side packet for one store, fulfillment warehouse, and planning run. Include daily sales and returns, stockout days, on-hand and inbound inventory, product lifecycle status, approved suppliers, case packs, lead time, target stock, and warehouse available-to-promise. Each record carries an ID, source system, timestamp, units, and scope. Validate joins and unit conversions before inference. Aggregate demand and project inventory in code. Missing sales must remain distinguishable from zero sales.

Use explicit freshness policies per feed. For example, require a same-business-day sales snapshot and a warehouse snapshot less than five minutes old for initial planning, subject to the actual feed SLA. Show the model trusted field names and IDs. Downstream services resolve those IDs against server-side records and reject cross-store or mismatched references.

## Harness engineering

1. Snapshot demand and product eligibility, then construct the set of replenishment candidates. Exclude discontinued and blocked SKUs before inference.
2. Parse the model response against a strict schema. Reject unknown fields, invalid IDs, nonpositive quantities, and quantities outside case-pack increments. Check that all cited evidence exists in the current run and belongs to the same store and SKU.
3. Compute the safe quantity in code from projected need, policy caps, budget, supplier constraints, and warehouse availability. Round down to a case-pack multiple. Reject above-limit proposals and surface the reason for review. Route unusual orders to authorized reviewers with evidence and expiry.
4. At commit, recheck lifecycle state, approval, budget, and current stock. Use a transactional reservation that updates only when enough available stock remains. If two stores compete for the same SKU, apply the allocator's priority and resolve any conflict before creating a PO.
5. Use a business idempotency key per store, replenishment run, supplier, and SKU. Persist accepted lines and an outbox event transactionally. The downstream purchasing integration also deduplicates by this key. Reconcile uncertain supplier responses before retrying.
6. Log input snapshot IDs, prompt and model versions, proposed quantities, validation decisions, approvals, and outgoing PO IDs. Enforce store-scoped access and retention on the audit trail. Provide a kill switch that pauses outbound writes while operations can still review proposals.

| Pilot failure | Production outcome |
| --- | --- |
| Model invents a sales figure | The harness derives demand from the sales snapshot. Invented or mismatched evidence IDs fail validation. |
| Model ignores warehouse limits | Quantity validation rejects excess requests. The atomic reservation prevents overselling when multiple stores qualify against the same snapshot. |
| Model orders 10,000 discontinued units | Lifecycle eligibility blocks the SKU before inference and again at commit. Review approval cannot bypass the block. |

## Rollout and measurement

Replay historical orders and test synthetic edge cases for missing records, stale snapshots, malicious supplier notes, case-pack rounding, races, and retries. Assert that zero invalid lines reach the purchasing integration. Compare recommendations with the existing replenishment rule in shadow mode. Track fill rate, stockout days, excess stock, planner overrides, validation failures by reason, and timeout rates by store and SKU. Start with reviewer-approved drafts in a limited cohort, then expand after measuring outcomes. Test rollback, reservation recovery, and vendor reconciliation before enabling unattended writes.
