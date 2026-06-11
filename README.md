# Project Sentinel
A Supply Chain intelligence platform on Palantir Foundry

## 🎥 Demo Walkthrough
[**Click here to watch the Demo Walkthrough Video (with playback speed controls)**](https://drive.google.com/file/d/1-GvzFoF2uHAT5Ub0MBQKhA7n1EiSGj1d/view?usp=sharing)

[![Sentinel Dashboard](images/sentinel_dashboard.png)](https://drive.google.com/file/d/1-GvzFoF2uHAT5Ub0MBQKhA7n1EiSGj1d/view?usp=sharing)



## 1. What Is Project Sentinel?
Project Sentinel is a supply chain intelligence platform built on Palantir Foundry. It takes real e-commerce sales data (125,200 outbound orders across ~2,500 cities), simulates warehouse inventory, and builds a complete decision-support system around it — from risk detection to AI-assisted replenishment to closed-loop feedback.

The core idea is simple: **SENSE → THINK → ACT → REMEMBER**.
- **SENSE** — Ingest sales data, compute demand metrics, detect trends and seasonality
- **THINK** — Score stockout risk, classify urgency, generate prescriptive recommendations
- **ACT** — Humans approve, override, or reject replenishment orders via a Workshop dashboard or AI chatbot
- **REMEMBER** — Every decision writes back to the system. Inventory updates. Risk recalculates. The loop closes.

## 2. The Data — Being Honest About What We Have
The dataset is the DataCo Supply Chain Dataset — 125,200 rows of outbound e-commerce orders. This is sales data: what customers bought, when, where, and how much.

**What it is not**: real warehouse management data. There are no purchase orders, no supplier lead times, no actual inventory counts, no receiving dock logs. Every supply chain system needs both a demand signal and a supply signal — we have only the demand side.

### How We Bridged the Gap
Rather than pretend the data was something it wasn't, we made an explicit engineering decision: simulate a starting inventory of 500 units per SKU-warehouse combination at the beginning of the data period, then burn it down as sales orders flow through. This gives us 31,606 SKU-warehouse combinations to monitor.

This simulation is the foundation that makes everything else possible. It's not real inventory — it's a stress test. It asks: *"Given this demand pattern, how would inventory behave? Where would stockouts hit? What would good replenishment look like?"*

The data also contains columns we haven't used yet (delivery timing, profit margins, fraud flags) that could power additional analytics in the future.

## 3. How the Data Pipeline Works
The data flows through four stages, from raw ingestion to the Ontology:

**Stage 1: Raw → Silver (Sanitize)**
The raw sales data is cleaned: column names are standardized to snake_case, dates are parsed, and a unique `sku_state_id` is created by combining product ID and warehouse ID. Result: 125,200 clean order records.

**Stage 2: Silver → Gold (Compute Intelligence)**
Two things happen at this stage:
- **Inventory State** — The 500-unit starting inventory is burned down by sales. Each SKU gets a current stock level, incoming stock (from approved replenishment orders), and projected stock.
- **Demand Metrics** — For each of the 31,606 SKU-warehouse combinations, we calculate: average daily demand, monthly averages (1m, 3m, 6m), demand volatility (coefficient of variation), trend direction and slope, seasonal patterns, and acceleration.

**Stage 3: Gold → Published (Score & Classify)**
Each SKU gets a composite risk assessment:
- **Days Until Stockout** — Current stock divided by daily demand. The most direct urgency signal.
- **Stockout Risk Bucket** — Classified as CRITICAL (≤7 days), HIGH (≤14), MODERATE (≤30), LOW (≤60), or SAFE (>60).
- **Composite Risk Score** — A 0–100 score blending days-until-stockout (40%), demand volatility (25%), trend direction (20%), and seasonal proximity (15%).
- **Recommended Action** — "EMERGENCY_REORDER", "INCREASE_SAFETY_STOCK", "REORDER_SOON", "MONITOR", or "NO_ACTION" based on risk level.
- **Prescriptive Order Quantity** — A demand-based calculation for how much to reorder. Currently simplified to approximately 13 days of supply for the highest-demand SKUs.

**Stage 4: The Closed Loop**
This is where it gets interesting. When a user approves a replenishment order (via Workshop or the chatbot), that order is written to the action ledger. The ledger is materialized, and the pipeline picks up those approved quantities as incoming stock. Projected stock goes up. Risk goes down. The system responds to its own decisions.

## 4. The Ontology — Making Data Actionable
Three object types form the semantic layer:

**Sentinel SKU State (31,606 objects)**
Each object represents one product in one warehouse. It carries everything: current stock, demand metrics (daily, monthly, trend, seasonality, volatility), risk scores, recommended actions, and prescriptive order quantities. This is the object users interact with most — it's the heartbeat of the system.

**Sentinel Replenishment Order**
Every decision creates one of these. Each order tracks: which SKU it's for, the ordered quantity, who approved it, when, and the current status (APPROVED, OVERRIDE_APPROVED, REJECTED, CLOSED, PARTIAL, OVER_RECEIVED). These link back to the SKU they serve.

**Sentinel Health Snapshot (1 object)**
A single system-wide health record: total SKUs, how many are CRITICAL/HIGH/MODERATE/LOW/SAFE, average days until stockout, total projected stock, and a system health grade (A through F). This powers the KPI dashboard.

## 5. Actions — The Human in the Loop
Four action types let users make real decisions:
- **Approve Replenishment** — Accept the system's recommended order quantity. Creates an APPROVED order and updates the ledger.
- **Override Recommendation** — The system suggests 45 units but you know better — override with your own quantity and reason. Creates an OVERRIDE_APPROVED order.
- **Receive Goods** — When stock arrives, record the received quantity. The system auto-classifies: CLOSED (exact match), PARTIAL (under-delivery), or OVER_RECEIVED (excess).
- **Reject Order** — Decline a replenishment recommendation. Sets status to REJECTED.

The first three are function-backed (TypeScript V2 functions enforce business logic). The fourth is declarative. All four write to the same ledger, maintaining a complete audit trail of every decision.

## 6. The AI Chatbot — Sentinel Risk Advisor
The AIP Agent provides a natural language interface to the entire system. A user can type questions like:
- *"Show me all critical SKUs"* — Returns a formatted list with demand-adjusted order quantities
- *"Explain the risk for Perfect Fitness Perfect Rip Deck"* — GPT-4.1 mini generates a deep analysis: current stock, demand trajectory, trend, seasonality, volatility, and a specific recommendation
- *"What if demand increases by 30%?"* — Runs a what-if simulation showing how days-until-stockout and risk buckets would change
- *"How healthy is the system?"* — Returns KPIs: total SKUs, risk distribution, average days to stockout, system grade
- *"Show me open orders"* — Lists orders awaiting goods receipt

**How It Works Under the Hood**
The chatbot uses a smart routing architecture. A single entry-point function (`askSentinel`) classifies the user's intent into one of 9 categories using pattern matching, then routes to the appropriate specialized function. Only two paths use an LLM (GPT-4.1 mini): deep SKU risk explanations and general informational questions. Everything else — risk lists, system health, simulations, order queries — is computed directly from Ontology data without any AI generation, ensuring speed and determinism.

## 7. The Workshop Dashboard
The operational interface brings everything together in one screen:
- **3 KPI Cards** — System health grade, total SKUs at risk, average days to stockout
- **SKU Risk Table** — All 31,606 SKUs sortable by risk score, filterable by risk bucket, with stock levels and recommendations visible
- **Recent Decisions Table** — Shows all replenishment orders with their status
- **4 Action Buttons** — Approve, Override, Receive Goods, Reject — all wired to the function-backed actions
- **AI Chatbot Panel** — The Sentinel Risk Advisor embedded directly in the dashboard

A user's workflow: scan the KPI cards → drill into the risk table → select a critical SKU → review the recommendation → approve or override → see the order appear in the decisions table. Or just ask the chatbot.

## 8. What This Project Demonstrates
Project Sentinel was built as an architectural proof-of-concept. Here's what it proves:
- **End-to-end data pipeline** — Raw data → cleaned → enriched → scored → published to Ontology, with full lineage
- **Ontology design** — Three object types with meaningful properties, links, and a backing data architecture
- **Closed-loop feedback** — Actions write back, materialization feeds the pipeline, risk recalculates — the system learns from its own decisions
- **AI-powered decision support** — An AIP Agent with smart routing, LLM-powered analysis, and deterministic data queries
- **Function-backed actions** — TypeScript V2 functions enforcing business logic on every decision
- **Operational application** — A Workshop dashboard where a supply chain manager can monitor, decide, and act

## 9. The Bottom Line
Project Sentinel started with a dataset of sales orders and turned it into a living, breathing supply chain decision system. The inventory is simulated, and we're upfront about that. But the architecture is real: the pipeline processes real demand signals, the risk engine scores real patterns, the actions enforce real business logic, and the chatbot delivers real insights.

The simulation was the bridge. The architecture is the point.

Give this system real inventory data — actual warehouse counts, supplier lead times, purchase orders — and every piece snaps into place. The pipeline, the Ontology, the actions, the chatbot, the closed loop — all of it was built to handle the real thing. We just proved it works with what we had.

---

## Local Pipeline Setup and Execution

This repository contains the local Python forecasting and modeling pipeline that runs the foundational intelligence for Sentinel.

### Project Structure
- `src/`: Core pipeline scripts (ingestion, inventory, timeseries, ontology engine).
- `notebooks/`: Jupyter notebooks for data discovery and masterclasses.
- `experiments/`: Assorted experimental scripts, simulations, and backups (ignored in git).
- `tests/`: Automated tests (e.g., using pytest).

### Running the Pipeline

You can run the entire local pipeline with:
```bash
python src/run_pipeline.py
```

### Setup

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. (Optional) Run tests:
   ```bash
   pytest tests/
   ```

## Architecture Diagram
![Architecture Diagram](images/architecture_121514.png)
