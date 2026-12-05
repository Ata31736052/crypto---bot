Run 160 final corrected controlled Spot replay trigger
period_start_utc=2026-05-18T06:00:00Z
period_end_utc=2026-11-14T06:00:00Z
universe_artifact_run_id=47268566641
universe_artifact_id=15809883463
universe_snapshots=4320
empty_snapshots=0
historical_symbols_union=407
dynamic_warmup=enabled
symbol_specific_execution_boundary=enabled
contiguous_signal_execution_bar=required
mode=long_only_cash_spot
initial_capital_usdt=1000
risk_pct=1.0
max_position_pct=100
fee_bps_per_side=10
slippage_bps_per_side=5

HTF ablation matrix B=disable all HTF hard vetoes; C=keep hard vetoes but remove HTF quality bonus. A baseline is Run 171.


EXIT SENSITIVITY SCREEN (isolated branch only)
period=30d screening ending 2026-11-14T06:00:00Z
HTF_MODE=A
variants=BASELINE,INV_DELAY_1,INV_DELAY_2,INV_MIN_HOLD_2H,INV_MIN_HOLD_4H,TP1_30,TP1_70
production_code_changed=false
telegram_changed=false
