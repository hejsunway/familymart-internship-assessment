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

## Walkthrough of one replenishment run

At 06:00 MYT, warehouse `WH-KL` has 48 units of active SKU `MILK-1L` available to promise. The units come in cases of 12. Store S017 has 12 units on hand, 12 inbound and expects to sell 60 units before the next delivery. The policy carries a 12-unit safety buffer. Its replenishment need is `60 + 12 - 12 - 12 = 48` units. A validated cap of 36 means S017 can request three cases. A second store, S081, also qualifies for three cases.

The planning service derives the cap before inference and gives the model a scoped candidate and evidence references. Store, warehouse, run, snapshot version and case-pack size are attached by the server. The prompt says to propose an integer case count within the supplied cap or abstain. The model returns only the candidate ID, case count, reason and evidence IDs.

```json
{
  "candidate_id": "S017-MILK-1L",
  "case_count": 3,
  "reason": "BELOW_TARGET",
  "evidence_ids": ["sales:S017:v42", "stock:S017:v91", "atp:WH-KL:v88"]
}
```

The schema requires exactly those four fields. `case_count` is an integer greater than zero, `reason` comes from a fixed enum, and the evidence list must contain the sales, store inventory and warehouse records referenced by the server's candidate. The server independently loads the candidate, recomputes the 36-unit cap, and calculates `3 × 12 = 36`. A candidate with a stale record goes back to planning with `STALE_EVIDENCE`. A counterfactual response of 834 cases or an invented sales ID fails before review. If the product master changes to discontinued after approval, commit rejects the draft with `SKU_DISCONTINUED`.

When S017 and S081 compete for stock, the allocator groups proposals by warehouse and SKU. It orders them by projected hours to stockout and uses the store ID to break ties. If S017 will run out first, it gets 36 units and S081 has at most 12 available. S081's three-case draft moves to `STOCK_CHANGED` and can be replanned for one case. Its original approval is tied to its proposal version and cannot authorize a replacement.

The purchasing database owns an eligibility gate that the product-master workflow updates synchronously before a discontinuation takes effect. Eligibility updates and purchasing transactions lock the same SKU gate row. If the gate cannot be updated, operations pause writes for that SKU until the change can be reconciled. Within one database transaction, purchasing checks the gate, approval version and expiration, reserves budget and inventory with conditional updates, and inserts the accepted line and outbox event. The dispatch worker rechecks eligibility before handing a queued order to the supplier. A blocked queued line is canceled with its reservations released. Once the supplier accepts an order, cancellation follows the supplier workflow. Any failed predicate rolls back both reservations. The stock predicate requires `available_units >= requested_units` at the time of update. A unique constraint on the business idempotency key makes a duplicate delivery return the existing purchase line ID. The outbox worker sends the same key to the supplier and records the acknowledgement. If the acknowledgement is lost, it checks by supplier reference before attempting a resend. A reservation can expire while a draft is pending, and a dispatched order retains its reservation until acknowledgement or reconciliation.

## Operating the morning run

Queue one planning job per store and split oversized jobs by warehouse. Use bounded concurrency and backoff for retryable tool failures so the 500-store run stays within service limits. Processing can continue for unaffected stores while failed stores remain deferred with a reason visible to planners. A later delivery of the same run key resumes pending work. It consults committed line IDs before any reservation or supplier call.

Use the following as initial pilot gates, with operations signing off on the thresholds before rollout.

| Check | Gate |
| --- | --- |
| Replayed discontinued SKU, invented evidence, and allocation race | Zero invalid purchase lines and zero negative availability |
| Duplicate message and lost supplier acknowledgement | One purchase line and one supplier order for the same business key |
| Shadow run behind a slow warehouse feed | Expired snapshots yield deferred proposals. No writes are attempted. |
| Run deadline | At least 99% of eligible stores receive a draft or a documented defer reason by 07:00 MYT |
| Limited reviewer pilot | Compare fill rate, excess units and manual overrides against the existing rule before expanding |
