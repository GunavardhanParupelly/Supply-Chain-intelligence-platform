import os
import subprocess
import sys

def run_step(script_name):
    # Resolve script path relative to the directory of this runner file
    base_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.dirname(base_dir)
    script_path = os.path.join(base_dir, script_name)
    
    print(f"\n========================================")
    print(f"Executing: {script_path}")
    print(f"========================================")
    result = subprocess.run([sys.executable, script_path], capture_output=True, text=True, cwd=project_root)
    print(result.stdout)
    if result.stderr:
        print("ERRORS:")
        print(result.stderr)

if __name__ == "__main__":
    print("--- STARTING SENTINEL PIPELINE ---")
    run_step("ingestion_bronze.py")
    run_step("inventory_silver.py")
    run_step("gold_demand_timeseries.py")
    run_step("gold_ontology_engine.py")
    print("--- PIPELINE COMPLETE ---")

