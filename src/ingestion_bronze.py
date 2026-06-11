import pandas as pd
import os
import glob

# --- GLOBAL CONSTANTS ---
INPUT_DIR = "input_data"
OUTPUT_DIR = "output_data"
QUARANTINE_FILE = os.path.join(OUTPUT_DIR, "gold_quarantine_ledger.csv")
SILVER_FILE = os.path.join(OUTPUT_DIR, "silver_sanitized.csv")

INVALID_STATES = [
    "CANCELLED",
    "SUSPECTED_FRAUD",
    "RETURNED",
    "REFUNDED"
]

def local_foundation():
    print("--- [SENSE & VALIDATE] Local Foundation Starting ---")
    
    # 1. READ ALL NEW ORDER FILES (Targeting 2015, 2016, 2017, and 2018)
    all_files = glob.glob(os.path.join(INPUT_DIR, "reaildata split", "real_data_load_*.csv"))
    # Filter for 2015, 2016, 2017, and 2018
    order_files = [f for f in all_files if ("2015" in f or "2016" in f or "2017" in f or "2018" in f) and "receipt" not in f and "forecast" not in f]
    
    if not order_files:
        print("--- [INGESTION] Local Foundation Starting ---")
        return
    
    # --- IDEMPOTENCY: WATERMARK CHECK ---
    watermark_file = "output_data/watermark_foundation.txt"
    latest_mod_time = max([os.path.getmtime(f) for f in order_files])
    
    if os.path.exists(watermark_file):
        with open(watermark_file, "r") as wf:
            last_run_time = float(wf.read().strip())
        if latest_mod_time <= last_run_time:
            print("Idempotency Shield Active: No new data detected. Exiting gracefully.")
            return
    
    dfs = [pd.read_csv(f) for f in order_files]
    df = pd.concat(dfs, ignore_index=True)
    
    # 2. FRAUD & DQ FIREWALL (Flagging instead of Removing)
    # We explicitly flag 'SUSPECTED_FRAUD' and 'CANCELED' as risks
    df['is_fraud_risk'] = df['Order Status'].isin(INVALID_STATES) | df['Order Status'].isna()
    df['is_clean_sale'] = ~df['is_fraud_risk']
    
    print(f"Firewall Check: {df['is_fraud_risk'].sum()} risk rows flagged for the Security Ledger.")
    
    # 3. SCHEMA NORMALIZATION
    df = df.rename(columns={
        "Product Card Id": "product_id",
        "Order City": "warehouse_id",
        "Order Item Id": "order_item_id",
        "Order Item Quantity": "order_quantity",
        "order date (DateOrders)": "order_date",
        "Sales": "sales_amount",
        "Benefit per order": "benefit_amount",
        "Product Name": "product_name",
        "Order Status": "order_status"
    })
    
    # Derived Forensic Columns
    df['is_loss_event'] = pd.to_numeric(df['benefit_amount'], errors='coerce') < 0
    
    # Cast to ensure schema contract
    df['product_id'] = df['product_id'].astype(str)
    df['warehouse_id'] = df['warehouse_id'].str.strip().str.upper()
    df['order_item_id'] = df['order_item_id'].astype(str)
    df['order_quantity'] = pd.to_numeric(df['order_quantity'], errors='coerce')
    df['order_date'] = pd.to_datetime(df['order_date'], errors='coerce')

    # 4. DQ FIREWALL
    df['dq_reason'] = "clean"
    
    mask_missing_id = df['product_id'].isnull() | (df['product_id'].str.strip() == "")
    mask_missing_wh = df['warehouse_id'].isnull() | (df['warehouse_id'].str.strip() == "")
    mask_invalid_qty = df['order_quantity'] <= 0
    mask_invalid_date = df['order_date'].isnull()
    
    df.loc[mask_missing_id, 'dq_reason'] = "missing_product_id"
    df.loc[mask_missing_wh, 'dq_reason'] = "missing_warehouse"
    df.loc[mask_invalid_qty & (df['order_quantity'] == 0), 'dq_reason'] = "invalid_quantity"
    df.loc[mask_invalid_date, 'dq_reason'] = "invalid_date"

    # 5. THE GREAT SPLIT
    # Quarantine gets DQ failures AND Fraud Risks
    bad_rows = df[(df['dq_reason'] != "clean") | (df['is_fraud_risk'] == True)].copy()
    good_rows = df[df['dq_reason'] == "clean"].copy() # Good rows still contain fraud, handled downstream by is_clean_sale
    
    # Slim down bad_rows to a PII-free forensic schema for the Gold Ledger
    forensic_cols = [
        'product_id', 'warehouse_id', 'order_item_id', 'order_status', 
        'dq_reason', 'is_fraud_risk', 'benefit_amount', 'order_date'
    ]
    available_cols = [c for c in forensic_cols if c in bad_rows.columns]
    bad_rows_slim = bad_rows[available_cols]
    
    # 6. WRITE OUTPUTS
    bad_rows_slim.to_csv(QUARANTINE_FILE, index=False)
    print(f"Quarantined {len(bad_rows_slim)} forensic records to {QUARANTINE_FILE}")
    
    # Clean Silver (with Dedupe)
    good_rows = good_rows.drop_duplicates(subset=["order_item_id"])
    good_rows.to_csv(SILVER_FILE, index=False)
    print(f"Saved {len(good_rows)} sanitized records to {SILVER_FILE}")
    
    # Update Watermark
    with open(watermark_file, "w") as wf:
        wf.write(str(latest_mod_time))

if __name__ == "__main__":
    local_foundation()
