import pandas as pd
import numpy as np
import os
from datetime import datetime

# Input/Output paths
SILVER_FILE = "output_data/silver_sanitized.csv"
OUTPUT_FILE = "output_data/gold_demand_metrics.csv"

def compute_timeseries_metrics():
    print("--- [GOLD DEMAND] Checking for Monthly Metric Refresh ---")
    
    # 0. MONTHLY OPTIMIZATION: Check if we already computed this month
    if os.path.exists(OUTPUT_FILE):
        file_mod_time = datetime.fromtimestamp(os.path.getmtime(OUTPUT_FILE))
        current_time = datetime.now()
        if file_mod_time.month == current_time.month and file_mod_time.year == current_time.year:
            print(f"[IDEMPOTENCY] Historical metrics are already fresh (Updated: {file_mod_time.strftime('%Y-%m-%d')}). Skipping.")
            return

    if not os.path.exists(SILVER_FILE):
        print("! Error: silver_sanitized.csv not found.")
        return

    df = pd.read_csv(SILVER_FILE)
    df['order_date'] = pd.to_datetime(df['order_date'])
    
    # 1. Monthly Aggregation
    df['month_year'] = df['order_date'].dt.to_period('M')
    monthly_demand = df.groupby(['product_id', 'warehouse_id', 'month_year'])['order_quantity'].sum().reset_index()
    monthly_demand = monthly_demand.sort_values(['product_id', 'warehouse_id', 'month_year'])

    results = []

    # Process each SKU-Warehouse combination
    for (pid, wh), group in monthly_demand.groupby(['product_id', 'warehouse_id']):
        # Ensure we have a continuous time series for the last 24 months (if possible)
        # For simplicity, we'll use what's available in the group
        
        vals = group['order_quantity'].values
        n = len(vals)
        
        if n == 0:
            continue

        # Metrics
        avg_monthly_demand = np.mean(vals)
        
        # Trend Slope (Linear Regression)
        if n > 1:
            x = np.arange(n)
            slope, _ = np.polyfit(x, vals, 1)
        else:
            slope = 0
            
        demand_trend_label = "STABLE"
        if slope > 0.5: # Threshold for growing
            demand_trend_label = "GROWING"
        elif slope < -0.5:
            demand_trend_label = "DECLINING"

        # Acceleration: Last 3m vs Previous 3m
        if n >= 6:
            last_3 = np.mean(vals[-3:])
            prev_3 = np.mean(vals[-6:-3])
            acceleration_pct = ((last_3 / prev_3) - 1) if prev_3 > 0 else 0
        else:
            acceleration_pct = 0

        # Seasonality
        group_months = group.copy()
        group_months['month'] = group_months['month_year'].dt.month
        seasonal_avg = group_months.groupby('month')['order_quantity'].mean()
        peak_month_num = seasonal_avg.idxmax()
        seasonal_peak_month = datetime(2000, peak_month_num, 1).strftime('%B')
        
        # Seasonal Factor (Latest month / Average)
        seasonal_factor = (vals[-1] / avg_monthly_demand) if avg_monthly_demand > 0 else 1.0

        # Historical averages
        last_6m_avg = np.mean(vals[-6:]) if n >= 6 else avg_monthly_demand
        last_3m_avg = np.mean(vals[-3:]) if n >= 3 else avg_monthly_demand
        
        # Volatility (CV)
        volatility_cv = (np.std(vals) / avg_monthly_demand) if avg_monthly_demand > 0 else 0

        results.append({
            'product_id': pid,
            'warehouse_id': wh,
            'avg_monthly_demand': round(avg_monthly_demand, 2),
            'demand_trend_slope': round(slope, 3),
            'demand_trend_label': demand_trend_label,
            'demand_acceleration_pct': round(acceleration_pct * 100, 2),
            'seasonal_peak_month': seasonal_peak_month,
            'seasonal_factor': round(seasonal_factor, 2),
            'last_6m_avg': round(last_6m_avg, 2),
            'last_3m_avg': round(last_3m_avg, 2),
            'demand_volatility_cv': round(volatility_cv, 3)
        })

    metrics_df = pd.DataFrame(results)
    metrics_df.to_csv(OUTPUT_FILE, index=False)
    print(f"[OK] Computed metrics for {len(metrics_df)} SKU-Warehouse pairs.")

if __name__ == "__main__":
    compute_timeseries_metrics()
