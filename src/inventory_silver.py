import pandas as pd
import os

# --- GLOBAL CONSTANTS ---
SILVER_FILE = "output_data/silver_sanitized.csv"
RECEIPTS_FILE = "output_data/silver_receipts.csv"
STATE_FILE = "output_data/silver_inventory_state.csv"
PROCESSED_ORDER_IDS = "output_data/processed_order_ids.csv"
PROCESSED_RECEIPT_IDS = "output_data/processed_receipt_ids.csv"
DEFAULT_STOCK = 500

def local_state_engine():
    print("--- [THINK & REMEMBER] Local State Engine Starting ---")
    
    # 1. IDEMPOTENCY & WATERMARKING
    watermark_file = "output_data/watermark_state_engine.txt"
    if not os.path.exists(SILVER_FILE):
        print("ERROR: Silver file not found. Run Foundation first.")
        return
        
    latest_sales_ts = os.path.getmtime(SILVER_FILE)
    latest_rec_ts = os.path.getmtime(RECEIPTS_FILE) if os.path.exists(RECEIPTS_FILE) else 0
    
    if os.path.exists(watermark_file):
        with open(watermark_file, "r") as wf:
            watermarks = wf.read().split(',')
            last_sales_ts = float(watermarks[0])
            last_rec_ts = float(watermarks[1]) if len(watermarks) > 1 else 0
            
        if latest_sales_ts <= last_sales_ts and latest_rec_ts <= last_rec_ts:
            print("Idempotency Shield Active: No new data detected. Exiting gracefully.")
            return

    # 2. LOAD DATA
    new_data = pd.read_csv(SILVER_FILE)
    if os.path.exists(PROCESSED_ORDER_IDS):
        processed_ids = pd.read_csv(PROCESSED_ORDER_IDS)['order_item_id'].astype(str).unique()
        new_data = new_data[~new_data['order_item_id'].astype(str).isin(processed_ids)]

    receipts_data = pd.read_csv(RECEIPTS_FILE) if os.path.exists(RECEIPTS_FILE) else pd.DataFrame()
    if not receipts_data.empty and os.path.exists(PROCESSED_RECEIPT_IDS):
        processed_pos = pd.read_csv(PROCESSED_RECEIPT_IDS)['po_id'].astype(str).unique()
        receipts_data = receipts_data[~receipts_data['po_id'].astype(str).isin(processed_pos)]

    # 3. LOAD PREVIOUS STATE (The "Current Truth")
    if os.path.exists(STATE_FILE):
        old_state = pd.read_csv(STATE_FILE)
    else:
        old_state = pd.DataFrame(columns=['product_id', 'warehouse_id', 'current_stock', 'last_update_ts'])

    # 4. ELITE UPSERT LOGIC (Keyed Merge on Product + Warehouse)
    # This prevents stacking and ensures 1 unique row per SKU.
    qty_delta = new_data[new_data['is_clean_sale'] == True].groupby(['product_id', 'warehouse_id']).agg({'order_quantity': 'sum'}).reset_index().rename(columns={'order_quantity': 'batch_out'}) if not new_data.empty else pd.DataFrame(columns=['product_id', 'warehouse_id', 'batch_out'])
    rec_delta = receipts_data.groupby(['product_id', 'warehouse_id']).agg({'received_qty': 'sum'}).reset_index().rename(columns={'received_qty': 'batch_in'}) if not receipts_data.empty else pd.DataFrame(columns=['product_id', 'warehouse_id', 'batch_in'])

    # The Keyed Merge
    merged = pd.merge(old_state, qty_delta, on=['product_id', 'warehouse_id'], how='outer')
    merged = pd.merge(merged, rec_delta, on=['product_id', 'warehouse_id'], how='outer')
    
    merged['current_stock'] = merged['current_stock'].fillna(DEFAULT_STOCK)
    merged['batch_out'] = merged['batch_out'].fillna(0)
    merged['batch_in'] = merged['batch_in'].fillna(0)
    
    # Calculate Final Running Balance
    merged['current_stock'] = (merged['current_stock'] - merged['batch_out'] + merged['batch_in']).clip(lower=0)
    merged['last_update_ts'] = pd.Timestamp.now()

    # 5. DEDUPLICATE & WRITE (SCD Type 1 Consistency)
    final_state = merged[['product_id', 'warehouse_id', 'current_stock', 'last_update_ts']].drop_duplicates(subset=['product_id', 'warehouse_id'], keep='last')
    final_state.to_csv(STATE_FILE, index=False)
    
    # Update trackers
    if not new_data.empty:
        new_data[['order_item_id']].drop_duplicates().to_csv(PROCESSED_ORDER_IDS, mode='a', header=not os.path.exists(PROCESSED_ORDER_IDS), index=False)
    if not receipts_data.empty:
        receipts_data[['po_id']].drop_duplicates().to_csv(PROCESSED_RECEIPT_IDS, mode='a', header=not os.path.exists(PROCESSED_RECEIPT_IDS), index=False)
    
    # 6. RECONCILIATION LOOP
    ledger_path = "output_data/gold_action_writeback_ledger.csv"
    if not receipts_data.empty and os.path.exists(ledger_path):
        ledger_df = pd.read_csv(ledger_path)
        if 'order_id' in receipts_data.columns and 'order_id' in ledger_df.columns:
            rec_agg = receipts_data.groupby('order_id').agg({'received_qty': 'sum'}).reset_index()
            for idx, row in rec_agg.iterrows():
                mask = (ledger_df['order_id'] == row['order_id']) & (ledger_df['order_status'] != 'CLOSED')
                if mask.any():
                    approved = ledger_df.loc[mask, 'approved_quantity'].iloc[0]
                    rec_total = row['received_qty']
                    ledger_df.loc[mask, 'received_quantity'] = rec_total
                    ledger_df.loc[mask, 'variance_quantity'] = rec_total - approved
                    ledger_df.loc[mask, 'receipt_ts'] = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
                    ledger_df.loc[mask, 'order_status'] = "CLOSED" if rec_total >= approved else "PARTIAL"
            ledger_df.to_csv(ledger_path, index=False)
            print("[OK] Reconciliation Complete: Action ledger updated.")

    with open(watermark_file, "w") as wf:
        wf.write(f"{latest_sales_ts},{latest_rec_ts}")
    
    print(f"Inventory State updated (Type 1 Upsert). Rows: {len(final_state)}")

if __name__ == "__main__":
    local_state_engine()
