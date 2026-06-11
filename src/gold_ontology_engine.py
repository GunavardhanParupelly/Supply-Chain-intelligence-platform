import pandas as pd
import numpy as np
import os
from datetime import datetime

# ============================================================
# PROJECT SENTINEL: GOLD ONTOLOGY ENGINE (ELITE SCD TYPE 2)
# ============================================================

# Input Paths
CLEAN_SALES = "output_data/silver_sanitized.csv"
INVENTORY_STATE = "output_data/silver_inventory_state.csv"
ACTION_LEDGER = "output_data/gold_action_writeback_ledger.csv"

# Output Path (SCD Type 2 History)
ONTOLOGY_OUTPUT = "output_data/published_sku_state.csv"

def run_gold_engine():
    print("--- [GOLD ENGINE] Initiating Elite SCD Type 2 Processing ---")
    
    if not os.path.exists(CLEAN_SALES) or not os.path.exists(INVENTORY_STATE):
        print("! Error: Missing Silver input data.")
        return

    # 1. LOAD TRUTH
    df = pd.read_csv(INVENTORY_STATE)
    sales = pd.read_csv(CLEAN_SALES)
    
    if 'product_name' not in df.columns:
        df['product_name'] = "SKU_" + df['product_id'].astype(str)

    # 2. LOAD SUPPLY SIGNALS (Only include PENDING orders to avoid Double-Counting)
    if os.path.exists(ACTION_LEDGER):
        ledger = pd.read_csv(ACTION_LEDGER)
        open_orders = (
            ledger[ledger['receipt_ts'] == "PENDING"]
            .groupby(['product_id', 'warehouse_id'])['approved_quantity']
            .sum()
            .reset_index()
            .rename(columns={'approved_quantity': 'incoming_stock'})
        )
        open_orders['product_id'] = open_orders['product_id'].astype(str)
        df['product_id'] = df['product_id'].astype(str)
        df = pd.merge(df, open_orders, on=['product_id', 'warehouse_id'], how='left')
        if 'incoming_stock' not in df.columns:
            df['incoming_stock'] = 0
        df['incoming_stock'] = df['incoming_stock'].fillna(0) # Targeted fill
    else:
        df['incoming_stock'] = 0

    # 3. LOAD DEMAND SIGNALS (True Daily Burn Rate)
    sales['order_date'] = pd.to_datetime(sales['order_date'])
    daily_sales = sales.groupby(['product_id', 'warehouse_id', 'order_date'])['order_quantity'].sum().reset_index()
    demand_stats = daily_sales.groupby(['product_id', 'warehouse_id']).agg({
        'order_quantity': ['mean', 'std']
    }).reset_index()
    demand_stats.columns = ['product_id', 'warehouse_id', 'daily_demand', 'demand_volatility']
    demand_stats['product_id'] = demand_stats['product_id'].astype(str)
    df['product_id'] = df['product_id'].astype(str)
    df = pd.merge(df, demand_stats, on=['product_id', 'warehouse_id'], how='left')
    df['daily_demand'] = df['daily_demand'].fillna(0)
    df['demand_volatility'] = df['demand_volatility'].fillna(0)

    # 3b. LOAD TIME-SERIES METRICS (Level 1 Aggregations)
    DEMAND_METRICS = "output_data/gold_demand_metrics.csv"
    if os.path.exists(DEMAND_METRICS):
        ts_metrics = pd.read_csv(DEMAND_METRICS)
        ts_metrics['product_id'] = ts_metrics['product_id'].astype(str)
        df = pd.merge(df, ts_metrics, on=['product_id', 'warehouse_id'], how='left')
        print("[GOLD] Integrated Time-Series Metrics into SKU State.")

    # 3c. LOAD ML DEMAND FORECASTS (Level 2 ML Model)
    FORECAST_METRICS = "output_data/gold_demand_forecasts.csv"
    if os.path.exists(FORECAST_METRICS):
        fc_metrics = pd.read_csv(FORECAST_METRICS)
        fc_metrics['product_id'] = fc_metrics['product_id'].astype(str)
        df = pd.merge(df, fc_metrics, on=['product_id', 'warehouse_id'], how='left')
        print("[GOLD] Integrated ML Demand Forecasts into SKU State.")

    # 4. RECOMPUTE PROJECTED STATE (The Core SCM Equation)
    LEAD_TIME_DAYS = 7
    df['projected_stock'] = (df['current_stock'] + df['incoming_stock'] - (df['daily_demand'] * LEAD_TIME_DAYS)).clip(lower=0)

    # 5. RISK CLASSIFICATION (Restore logic for Snapshot)
    df['days_until_stockout'] = np.where(
        df['daily_demand'] > 0,
        (df['projected_stock'] / df['daily_demand']).clip(0, 365),
        365
    )
    
    # Advanced Risk Bucketing (Required for HealthSnapshot)
    risk_cond = [
        df['days_until_stockout'] < 3, 
        df['days_until_stockout'] < 7, 
        df['days_until_stockout'] < 14
    ]
    risk_vals = ['CRITICAL (0-3d)', 'MEDIUM (4-7d)', 'STABLE (8-14d)']
    df['stockout_risk_bucket'] = np.select(risk_cond, risk_vals, default='HEALTHY (>14d)')

    # 6. SOURCING PHYSICS (EOQ Protected)
    total_30d_demand = df['daily_demand'] * 30
    df['eoq_recommended'] = np.sqrt(np.maximum(0, (2 * total_30d_demand * 150) / (0.2 * 50))).round(0)
    df['safety_stock'] = (1.65 * df['demand_volatility'] * np.sqrt(LEAD_TIME_DAYS)).fillna(0).round(0)
    
    # 6b. Apply Demand Intelligence Logic
    # ----------------------------------
    # Current month for seasonality check
    current_month = datetime.now().strftime('%B')
    
    # Calculate multipliers
    # Acceleration applies only to GROWING trends
    df['accel_multiplier'] = np.where(df['demand_trend_label'] == 'GROWING', 1 + (df['demand_acceleration_pct']/100), 1.0)
    # Seasonal multiplier applies if we are in the peak month
    df['seasonal_multiplier'] = np.where(df['seasonal_peak_month'] == current_month, df['seasonal_factor'], 1.0)
    
    # Recommended Action: Standard inventory trigger OR ML stockout projection (stockout within 14 days)
    is_ml_stockout_threat = (df['predicted_stockout_date'].notna()) & (df['predicted_stockout_date'] != 'HEALTHY (>30d)')
    df['recommended_action'] = np.where(
        (df['projected_stock'] <= df['safety_stock']) | is_ml_stockout_threat,
        'TRIGGER_REPLENISHMENT',
        'MAINTAIN_LEVELS'
    )
    
    # Prescriptive Order Qty: Use ML upper 95% bound if available, otherwise fall back to EOQ with multipliers
    ml_order_qty = (df['prediction_upper_95'] - df['incoming_stock']).clip(lower=0).round(0)
    std_order_qty = ((df['eoq_recommended'] * df['accel_multiplier'] * df['seasonal_multiplier']) - df['incoming_stock']).clip(lower=0).round(0)
    
    has_ml = df['prediction_upper_95'].notna() & (df['prediction_upper_95'] > 0)
    
    df['prescriptive_order_qty'] = np.where(
        df['recommended_action'] == 'TRIGGER_REPLENISHMENT',
        np.where(has_ml, ml_order_qty, std_order_qty),
        0
    )

    # 7. Generate AIP Reasoning (Explainability Layer)
    # ------------------------------------------------
    def generate_explanation(row):
        trend = str(row['demand_trend_label'])
        accel = round(row['demand_acceleration_pct'], 1) if pd.notna(row['demand_acceleration_pct']) else 0.0
        peak = str(row['seasonal_peak_month'])
        factor = round(row['seasonal_factor'], 1) if pd.notna(row['seasonal_factor']) else 1.0
        
        has_fc = pd.notna(row['predicted_demand_30d']) and row['predicted_demand_30d'] > 0
        
        if has_fc:
            pred_val = row['predicted_demand_30d']
            lower_95 = row['prediction_lower_95']
            upper_95 = row['prediction_upper_95']
            acc = row['forecast_accuracy']
            so_date = row['predicted_stockout_date']
            conf = row['confidence_level']
            
            explanation = f"{row['product_name']} at {row['warehouse_id']}: ML model predicts {pred_val} units demand over next 30 days (95% CI: {lower_95}-{upper_95}) with {acc}% accuracy ({conf} confidence). "
            
            if so_date != 'HEALTHY (>30d)':
                explanation += f"Current stock is projected to run out on {so_date}. "
            else:
                explanation += "Current stock levels are projected to remain healthy. "
                
            if row['recommended_action'] == 'TRIGGER_REPLENISHMENT':
                explanation += f"Replenishment triggered: recommended order of {row['prescriptive_order_qty']} units (scaled to upper bound minus incoming stock) to cover potential demand peaks."
            else:
                explanation += "No replenishment needed at this time."
        else:
            if pd.isna(trend) or trend == "nan":
                return f"Order based on standard EOQ models for {row['product_name']}."
                
            explanation = f"{row['product_name']} at {row['warehouse_id']} has demand {trend.lower()} "
            
            if trend == "GROWING":
                explanation += f"at +{accel}% momentum. "
            
            if peak == current_month and factor > 1.0:
                explanation += f"SEASONAL SURGE: Applying {factor}x multiplier for {peak} peak. "
            else:
                explanation += f"Historical peak is {peak} ({factor}x normal). "
                
            if row['recommended_action'] == 'TRIGGER_REPLENISHMENT':
                explanation += f"Stock projected to hit {row['projected_stock']} units; replenishment triggered. "
                explanation += f"Current EOQ of {row['eoq_recommended']} recommended to cover demand. "
                if trend == "GROWING":
                    higher_qty = round(row['eoq_recommended'] * (1 + accel/100))
                    explanation += f"Suggest {higher_qty} units to cover acceleration."
            else:
                explanation += "Stock levels are currently sufficient."
                
        return explanation

    df['aip_explanation'] = df.apply(generate_explanation, axis=1)

    # 6. ELITE SCD TYPE 2 LOGIC (CLOSE & OPEN)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    df['sku_state_id'] = df['product_id'].astype(str) + "_" + df['warehouse_id'].astype(str)
    df['valid_from'] = now_str
    df['valid_to'] = "9999-12-31 23:59:59"
    df['is_current'] = True

    if os.path.exists(ONTOLOGY_OUTPUT):
        history = pd.read_csv(ONTOLOGY_OUTPUT)
        update_ids = df['sku_state_id'].unique()
        
        # CLOSE: Find current rows for these IDs and mark as historical
        mask = (history['sku_state_id'].isin(update_ids)) & (history['is_current'] == True)
        history.loc[mask, 'valid_to'] = now_str
        history.loc[mask, 'is_current'] = False
        
        # OPEN: Concatenate the new snapshots
        final_ontology = pd.concat([history, df], ignore_index=True)
    else:
        final_ontology = df

    final_ontology.to_csv(ONTOLOGY_OUTPUT, index=False)
    print(f"[OK] SCD Type 2 Transaction Complete. Total Ledger Rows: {len(final_ontology)}")

    # 8. EXECUTIVE MONITORING (The HealthSnapshot Object)
    health_summary = pd.DataFrame([{
        "snapshot_id": f"SNAP_{datetime.now().strftime('%Y%m%d%H%M')}",
        "total_skus": len(df),
        "critical_skus": len(df[df['stockout_risk_bucket'] == 'CRITICAL (0-3d)']),
        "warning_skus": len(df[df['stockout_risk_bucket'] == 'MEDIUM (4-7d)']),
        "health_percentage": (len(df[df['stockout_risk_bucket'] == 'HEALTHY (>14d)']) / len(df)) * 100 if len(df) > 0 else 0,
        "capital_at_risk": (df[df['stockout_risk_bucket'] != 'HEALTHY (>14d)']['eoq_recommended'] * 50).sum(),
        "timestamp": now_str,
        "is_current": True,
        "valid_from": now_str,
        "valid_to": "9999-12-31 23:59:59"
    }])

    SNAPSHOT_FILE = "output_data/published_health_snapshot.csv"
    if os.path.exists(SNAPSHOT_FILE):
        snap_history = pd.read_csv(SNAPSHOT_FILE)
        snap_history.loc[snap_history['is_current'] == True, 'valid_to'] = now_str
        snap_history.loc[snap_history['is_current'] == True, 'is_current'] = False
        health_snapshot = pd.concat([snap_history, health_summary], ignore_index=True)
    else:
        health_snapshot = health_summary

    health_snapshot.to_csv(SNAPSHOT_FILE, index=False)
    print(f"[OK] Executive Snapshot Updated. Health: {health_summary['health_percentage'].iloc[0]:.1f}% Stable.")

if __name__ == "__main__":
    run_gold_engine()
