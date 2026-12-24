#!/usr/bin/env python3
"""Independent closed-candle Price Action Pro portfolio replay. No production imports."""
from __future__ import annotations
import json, os, time, math, statistics
from pathlib import Path
from datetime import datetime, timezone, timedelta
import requests
import pandas as pd
import numpy as np
from price_action_pro.config import CONFIG
from price_action_pro.engine import analyze
from point_in_time_universe import load_point_in_time_universe, validate_snapshot_coverage, active_symbols_at, all_manifest_symbols

# Controlled research-only sensitivity inputs. Defaults preserve the validated strategy.
PA_DISPLACEMENT_ATR=float(os.getenv("PA_DISPLACEMENT_ATR", str(CONFIG["displacement_atr_multiple"])))
PA_SWEEP_LOOKBACK=int(os.getenv("PA_SWEEP_LOOKBACK", str(CONFIG["sweep_lookback"])))
if not 0.70 <= PA_DISPLACEMENT_ATR <= 1.50:
    raise ValueError("PA_DISPLACEMENT_ATR must be between 0.70 and 1.50")
if not 10 <= PA_SWEEP_LOOKBACK <= 40:
    raise ValueError("PA_SWEEP_LOOKBACK must be between 10 and 40")
CONFIG["displacement_atr_multiple"]=PA_DISPLACEMENT_ATR
CONFIG["sweep_lookback"]=PA_SWEEP_LOOKBACK

BASE=os.getenv("BINANCE_DATA_URL","https://data-api.binance.vision")
DAYS=max(30,min(365,int(os.getenv("PA_DAYS") or "30")))
MAX_SYMBOLS=max(10,min(CONFIG["universe_max_symbols"],int(os.getenv("PA_MAX_SYMBOLS") or "30")))
FEE=float(os.getenv("PA_FEE_BPS") or "10")/10000
SLIP=float(os.getenv("PA_SLIPPAGE_BPS") or "5")/10000
INITIAL=float(os.getenv("PA_INITIAL_CAPITAL",str(CONFIG["initial_capital_usdt"])))
RISK=float(os.getenv("PA_RISK_PCT",str(CONFIG["risk_per_trade_pct"])))/100
MAX_NOTIONAL=float(os.getenv("PA_MAX_NOTIONAL_PCT",str(CONFIG["max_position_pct_equity"])))/100
OUT=Path("price-action-results"); OUT.mkdir(exist_ok=True)
S=requests.Session(); S.headers.update({"User-Agent":"PriceActionProResearch/1.0"})
INTERVAL_MS=3600000
PIVOT_L=CONFIG["pivot_left"]
PIVOT_R=CONFIG["pivot_right"]
ATR_N=CONFIG["atr_period"]
SWEEP_WINDOW=CONFIG["sweep_lookback"]
PULLBACK_WINDOW=CONFIG["pullback_window"]
MINIMUM_BARS=CONFIG["minimum_bars"]
MIN_VOL_RATIO=CONFIG["minimum_volume_ratio"]
MIN_FVG_ATR_FRACTION=CONFIG["fvg_min_atr_fraction"]
MIN_SCORE=CONFIG["minimum_score"]
EQUAL_LEVEL_TOLERANCE_ATR=CONFIG["equal_level_tolerance_atr"]
MIN_STOP_PCT=CONFIG["minimum_stop_pct"]
MAX_STOP_PCT=CONFIG["maximum_stop_pct"]
MIN_ROOM_R=CONFIG["minimum_room_to_obstacle_r"]
TP1_R=CONFIG["tp1_r"]
TP2_R=CONFIG["tp2_r"]

def get_json(url,params=None):
    for attempt in range(6):
        r=S.get(url,params=params,timeout=45)
        if r.status_code in (418,429):
            time.sleep(min(60,2**attempt*2)); continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Binance rate limit retry exhausted")

def fetch_1h(symbol,start_ms,end_ms):
    local_dir=os.getenv("PA_LOCAL_KLINES_DIR")
    if local_dir:
        path=Path(local_dir)/f"{symbol}.csv"
        if not path.is_file():
            return pd.DataFrame()
        d=pd.read_csv(path,parse_dates=["open_time","close_time"])
        d["open_time"]=pd.to_datetime(d.open_time,utc=True)
        d["close_time"]=pd.to_datetime(d.close_time,utc=True)
        d=d[(d.open_time.astype("int64")//1_000_000>=start_ms)&(d.open_time.astype("int64")//1_000_000<end_ms)].copy()
        for c in ("open","high","low","close","volume"):
            d[c]=pd.to_numeric(d[c],errors="coerce")
        d=d.dropna(subset=["open","high","low","close","volume"]).sort_values("open_time").drop_duplicates("open_time")
        return d.reset_index(drop=True)
    rows=[]; cursor=start_ms
    while cursor<end_ms:
        batch=get_json(BASE+"/api/v3/klines",{"symbol":symbol,"interval":"1h","startTime":cursor,"endTime":end_ms,"limit":1000})
        if not batch: break
        rows.extend(batch); nxt=int(batch[-1][0])+INTERVAL_MS
        if nxt<=cursor: raise RuntimeError("Kline pagination stalled")
        cursor=nxt
        if len(batch)<1000: break
        time.sleep(.08)
    if not rows: return pd.DataFrame()
    d=pd.DataFrame(rows,columns=["open_time","open","high","low","close","volume","close_time","qv","trades","tb","tq","ignore"])
    d["open_time"]=pd.to_datetime(d.open_time,unit="ms",utc=True)
    d["close_time"]=pd.to_datetime(d.close_time,unit="ms",utc=True)
    for c in ("open","high","low","close","volume"): d[c]=pd.to_numeric(d[c],errors="coerce")
    d=d.dropna(subset=["open","high","low","close","volume"])
    d=d[d.close_time < pd.Timestamp.now(tz="UTC")].sort_values("open_time").drop_duplicates("open_time")
    if len(d) and (not all(math.isfinite(float(v)) for c in ("open","high","low","close","volume") for v in d[c])):
        raise RuntimeError(f"Nonfinite OHLCV {symbol}")
    return d.reset_index(drop=True)

_ATR_CACHE = {}

def _atr_series(d):
    key=id(d)
    cached=_ATR_CACHE.get(key)
    if cached is not None and cached[0] is d:
        return cached[1]
    high=d.high.to_numpy(dtype=float); low=d.low.to_numpy(dtype=float)
    close=d.close.to_numpy(dtype=float)
    prev=close[:-1]
    tr=high[1:]-low[1:]
    tr=np.maximum(tr,np.abs(high[1:]-prev))
    tr=__import__("numpy").maximum(tr,__import__("numpy").abs(low[1:]-prev))
    out=np.zeros(len(d),dtype=float)
    if len(tr)>=ATR_N:
        sums=np.convolve(tr,np.ones(ATR_N),mode="valid")
        out[ATR_N:]=sums/ATR_N
    _ATR_CACHE[key]=(d,out)
    return out

def atr_at(d,i):
    if i<ATR_N: return 0.0
    return float(_atr_series(d)[i])

# Build confirmed pivot indexes once per DataFrame. The old implementation
# repeatedly sliced pandas frames for every candle and every candidate sweep.
_PIVOT_CACHE = {}

def _all_pivots(d):
    key=id(d)
    cached=_PIVOT_CACHE.get(key)
    if cached is not None and cached[0] is d:
        return cached[1],cached[2]
    highs=[]; lows=[]
    hv=d.high.to_numpy(dtype=float); lv=d.low.to_numpy(dtype=float)
    for p in range(PIVOT_L, len(d)-PIVOT_R):
        hs=hv[p-PIVOT_L:p+PIVOT_R+1]
        ls=lv[p-PIVOT_L:p+PIVOT_R+1]
        h=hv[p]; lo=lv[p]
        if h==hs.max() and int((hs==h).sum())==1: highs.append((p,float(h)))
        if lo==ls.min() and int((ls==lo).sum())==1: lows.append((p,float(lo)))
    _PIVOT_CACHE[key]=(d,highs,lows)
    return highs,lows

def pivots_before(d, i):
    # Only pivots whose two right-side candles are closed by i; preserve
    # the original 60-candidate lookback exactly.
    from bisect import bisect_left
    all_highs,all_lows=_all_pivots(d)
    end=i-PIVOT_R
    start=max(PIVOT_L,end-60)
    hi_end=bisect_left(all_highs,(end,float("-inf")))
    lo_end=bisect_left(all_lows,(end,float("-inf")))
    hi_start=bisect_left(all_highs,(start,float("-inf")))
    lo_start=bisect_left(all_lows,(start,float("-inf")))
    return all_highs[hi_start:hi_end],all_lows[lo_start:lo_end]

def market_bias(d,i):
    hi,lo=pivots_before(d,i)
    if len(hi)<2 or len(lo)<2: return "NEUTRAL"
    if hi[-1][1]>hi[-2][1] and lo[-1][1]>lo[-2][1]: return "BULL"
    if hi[-1][1]<hi[-2][1] and lo[-1][1]<lo[-2][1]: return "BEAR"
    return "RANGE"

def resample_context(d,rule):
    x=d.set_index("open_time")
    z=x.resample(rule,label="left",closed="left").agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna()
    # Only completed context bars; timestamp denotes their open.
    return z.reset_index()

def completed_context_index(context, decision_open, duration):
    """Last context candle fully closed before the 1H decision candle opens."""
    return int(context.open_time.searchsorted(
        decision_open-pd.Timedelta(duration),side="right"
    ))-1

def volume_ratio(d,i):
    if i<20:return 0.0
    baseline=float(d.volume.iloc[i-20:i].median())
    return float(d.volume.iloc[i])/baseline if baseline>0 else 0.0

def equal_liquidity_pool(pivots, atr):
    values=[float(x[1]) for x in pivots[-6:]]
    tolerance=atr*EQUAL_LEVEL_TOLERANCE_ATR
    return any(abs(values[a]-values[b])<=tolerance
               for a in range(len(values)) for b in range(a+1,len(values)))

def candle_pattern_evidence(row, bullish):
    o,h,lo,c=map(float,(row.open,row.high,row.low,row.close))
    span=h-lo
    if span<=0:return False
    body=abs(c-o); body_fraction=body/span; close_location=(c-lo)/span
    if bullish:
        strong=(c>o and body_fraction>=.55 and close_location>=.70)
        pin=(min(o,c)-lo)>=max(body*2,.35*span) and close_location>=.60
    else:
        strong=(c<o and body_fraction>=.55 and close_location<=.30)
        pin=(h-max(o,c))>=max(body*2,.35*span) and close_location<=.40
    return strong or pin

def setup_at(symbol,bars_1h,bars_4h,bars_1d,i,diagnostics=None):
    """Use the canonical engine and optionally count rejected setup stages."""
    candidate=analyze(symbol,bars_1h[:i+1],bars_4h,bars_1d,diagnostics=diagnostics)
    if candidate is None:
        return None
    htf=candidate["htf_bias"]
    return {
        "side":candidate["side"],
        "stop":candidate["stop_loss"],
        "score":candidate["score"],
        "sweep_index":candidate["sweep_index"],
        "choch_index":candidate["choch_index"],
        "volume_ratio":candidate["volume_ratio"],
        "bias4":htf["4h"],
        "bias1d":htf["1d"],
        "fvg":candidate["evidence"]["fair_value_gap"],
        "order_block":candidate["evidence"]["order_block"],
        "signal_close":candidate["signal_close"],
    }

def simulate_trade(symbol,entry,stop,after,df,sell_signal_indices,qty):
    """Long-only Spot trade; bearish PA signal closes inventory, never opens a short."""
    risk=entry-stop
    t1=entry+risk*TP1_R; t2=entry+risk*TP2_R
    remaining=qty; realized=0.0; fees=entry*qty*FEE
    tp1=False; exit_reason="END"; exit_price=float(df.close.iloc[-1]); exit_index=len(df)-1
    for k in range(after,len(df)):
        b=df.iloc[k]; lo=float(b.low); hi=float(b.high)
        # Intrabar stop/targets happen before a signal can exit at the next open.
        stop_hit=lo<=stop
        tp1_hit=hi>=t1
        tp2_hit=hi>=t2
        if stop_hit:
            px=stop*(1-SLIP)
            realized+=(px-entry)*remaining
            fees+=px*remaining*FEE; remaining=0
            exit_reason="STOP"; exit_price=px; exit_index=k
            break
        if not tp1 and tp1_hit:
            part=qty*.5; px=t1*(1-SLIP)
            realized+=(px-entry)*part
            fees+=px*part*FEE; remaining-=part; tp1=True
            stop=entry
        if tp1 and tp2_hit and remaining>0:
            px=t2*(1-SLIP)
            realized+=(px-entry)*remaining
            fees+=px*remaining*FEE; remaining=0
            exit_reason="TP2"; exit_price=px; exit_index=k
            break
        # SELL candidates are indexed by their signal candle. The trade loop
        # starts at the next candle (after the BUY entry), so match k-1 and
        # exit at this candle's OPEN, not one candle later.
        if (k-1) in sell_signal_indices and remaining>0:
            px=float(df.open.iloc[k])*(1-SLIP)
            realized+=(px-entry)*remaining
            fees+=px*remaining*FEE; remaining=0
            exit_reason="PRICE_ACTION_SELL"; exit_price=px; exit_index=k
            break
    if remaining>0:
        px=exit_price*(1-SLIP)
        realized+=(px-entry)*remaining
        fees+=px*remaining*FEE
    return realized-fees,fees,exit_reason,tp1,exit_index

def main():
    configured_end=os.getenv("PA_END_UTC")
    end=(pd.Timestamp(configured_end).to_pydatetime() if configured_end else datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0))
    if end.tzinfo is None:
        raise ValueError("PA_END_UTC must include Z or an explicit UTC offset")
    end=end.astimezone(timezone.utc).replace(minute=0,second=0,microsecond=0)
    start=end-timedelta(days=DAYS+260)
    end_ms=int(end.timestamp()*1000); start_ms=int(start.timestamp()*1000)
    cutoff=pd.Timestamp(end-timedelta(days=DAYS))
    manifest_path=os.getenv("PA_UNIVERSE_MANIFEST","data/point_in_time_universe.csv")
    universe_snapshots=load_point_in_time_universe(manifest_path,CONFIG["minimum_24h_quote_volume_usdt"],MAX_SYMBOLS)
    validate_snapshot_coverage(universe_snapshots,cutoff,pd.Timestamp(end))
    symbols=all_manifest_symbols(universe_snapshots)
    if not symbols:
        raise RuntimeError("Point-in-time manifest contains no eligible symbols after Spot/volume/BTC filters.")
    (OUT/"universe_snapshot.json").write_text(json.dumps({
        "manifest_path":manifest_path,"snapshot_count":len(universe_snapshots),
        "first_snapshot_utc":universe_snapshots[0][0].isoformat(),
        "last_snapshot_utc":universe_snapshots[-1][0].isoformat(),
        "symbols_union":symbols,
        "selection":"point-in-time snapshots; per-snapshot Spot eligibility and 24h quote-volume ranking; BTCUSDT excluded",
        "max_symbols_per_snapshot":MAX_SYMBOLS,
        "minimum_24h_quote_volume_usdt":CONFIG["minimum_24h_quote_volume_usdt"],
        "snapshot_max_age_hours":26,
        "survivorship_bias_status":"MITIGATED_TO_EXTENT_MANIFEST_IS_COMPLETE_AND_ACCURATE"
    },indent=2))
    print(f"UNIVERSE point_in_time_symbols={len(symbols)} snapshots={len(universe_snapshots)} window={DAYS}d start={cutoff.isoformat()} end={end.isoformat()}",flush=True)
    datasets={}; events=[]; errors=[]; sell_alerts={}; gate_counts={}
    for n,symbol in enumerate(symbols,1):
        try:
            d=fetch_1h(symbol,start_ms,end_ms)
            if len(d)<MINIMUM_BARS:
                errors.append({"symbol":symbol,"error":"insufficient_history_for_minimum_bars","bars":len(d)}); continue
            h4=resample_context(d,"4h"); d1=resample_context(d,"1D")
            # Convert once; the canonical engine receives only candles available
            # at each decision point, never a future slice.
            bars_1h=d[["open","high","low","close","volume"]].to_dict("records")
            bars_4h=h4[["open","high","low","close","volume"]].to_dict("records")
            bars_1d=d1[["open","high","low","close","volume"]].to_dict("records")
            first=int(d.open_time.searchsorted(cutoff))
            sells=set(); seen=set()
            for i in range(max(first,MINIMUM_BARS),len(d)-1):
                ts=d.open_time.iloc[i]
                if symbol not in active_symbols_at(universe_snapshots,ts):
                    continue
                # Conservative HTF availability: include only context bars
                # fully closed before this 1H decision candle began.
                ix4=completed_context_index(h4,ts,"4h")
                ix1=completed_context_index(d1,ts,"1d")
                setup=setup_at(symbol,bars_1h,bars_4h[:ix4+1],bars_1d[:ix1+1],i,gate_counts)
                if not setup: continue
                key=(setup["side"],setup["sweep_index"],setup["choch_index"])
                if key in seen: continue
                seen.add(key)
                events.append({"symbol":symbol,"index":i,"time":ts,"side":setup["side"],"setup":setup})
                if setup["side"]=="SELL": sells.add(i)
            datasets[symbol]=d; sell_alerts[symbol]=sells
            print(f"[{n}/{len(symbols)}] {symbol}: bars={len(d)} candidates={sum(1 for e in events if e['symbol']==symbol)}",flush=True)
        except Exception as e:
            errors.append({"symbol":symbol,"error":str(e)})
            print(f"[{n}/{len(symbols)}] {symbol}: ERROR {e}",flush=True)

    # Shared Spot portfolio, one position at a time; all symbols are chronological.
    events.sort(key=lambda e:(e["time"],e["symbol"]))
    portfolio=INITIAL; peak=INITIAL; max_dd=0.0; trades=[]; busy_until=None
    for event in events:
        if event["side"]!="BUY": continue
        if busy_until is not None and event["time"]<=busy_until: continue
        symbol=event["symbol"]; d=datasets[symbol]; i=event["index"]
        if i+1>=len(d): continue
        entry=float(d.open.iloc[i+1])*(1+SLIP)
        stop=float(event["setup"]["stop"]); risk=entry-stop
        if risk<=0: continue
        equity=max(0.0,portfolio)
        qty=min((equity*RISK)/risk,(equity*MAX_NOTIONAL)/entry)
        if qty<=0: continue
        pnl,fees,reason,tp1,exit_index=simulate_trade(symbol,entry,stop,i+1,d,sell_alerts.get(symbol,set()),qty)
        portfolio+=pnl; peak=max(peak,portfolio)
        max_dd=max(max_dd,(peak-portfolio)/peak if peak else 0)
        exit_time=d.open_time.iloc[exit_index]; busy_until=exit_time
        setup=event["setup"]
        trades.append({"symbol":symbol,"side":"BUY","signal_time":event["time"].isoformat(),"entry_time":d.open_time.iloc[i+1].isoformat(),"exit_time":exit_time.isoformat(),"entry":entry,"stop":stop,"qty":qty,"score":setup["score"],"volume_ratio":setup["volume_ratio"],"bias4h":setup["bias4"],"bias1d":setup["bias1d"],"sweep_time":d.open_time.iloc[setup["sweep_index"]].isoformat(),"choch_time":d.open_time.iloc[setup["choch_index"]].isoformat(),"pnl_net":pnl,"fees":fees,"exit_reason":reason,"tp1_hit":tp1,"equity_after":portfolio})
    wins=[t for t in trades if t["pnl_net"]>0]; losses=[t for t in trades if t["pnl_net"]<=0]
    gross_win=sum(t["pnl_net"] for t in wins); gross_loss=abs(sum(t["pnl_net"] for t in losses))
    def grouped_attribution(key_fn):
        groups={}
        for trade in trades:
            key=str(key_fn(trade))
            bucket=groups.setdefault(key,{"trades":0,"wins":0,"net_pnl_usdt":0.0,"gross_profit_usdt":0.0,"gross_loss_usdt":0.0})
            pnl=float(trade["pnl_net"])
            bucket["trades"]+=1
            bucket["net_pnl_usdt"]+=pnl
            if pnl>0:
                bucket["wins"]+=1
                bucket["gross_profit_usdt"]+=pnl
            elif pnl<0:
                bucket["gross_loss_usdt"]+=abs(pnl)
        for bucket in groups.values():
            bucket["win_rate_pct"]=100*bucket["wins"]/bucket["trades"] if bucket["trades"] else 0.0
            bucket["profit_factor"]=bucket["gross_profit_usdt"]/bucket["gross_loss_usdt"] if bucket["gross_loss_usdt"] else None
            for field in ("net_pnl_usdt","gross_profit_usdt","gross_loss_usdt"):
                bucket[field]=round(bucket[field],4)
        return groups
    score_band=lambda t: "score_7" if float(t.get("score",0))<8 else ("score_8" if float(t.get("score",0))<9 else "score_9_plus")
    volume_band=lambda t: "below_1.20x" if float(t.get("volume_ratio",0))<1.2 else ("1.20x_to_1.49x" if float(t.get("volume_ratio",0))<1.5 else "1.50x_plus")
    htf_band=lambda t: "both_aligned" if t.get("bias4h")==t.get("bias1d") and t.get("bias4h") in ("BULL","BEAR") else "mixed_or_neutral"
    losing_streak=longest=0
    for trade in trades:
        if float(trade["pnl_net"])<=0:
            losing_streak+=1
            longest=max(longest,losing_streak)
        else:
            losing_streak=0
    loss_attribution={
        "by_exit_reason":grouped_attribution(lambda t:t.get("exit_reason","UNKNOWN")),
        "by_score_band":grouped_attribution(score_band),
        "by_volume_band":grouped_attribution(volume_band),
        "by_htf_alignment":grouped_attribution(htf_band),
        "average_win_usdt":sum(t["pnl_net"] for t in wins)/len(wins) if wins else None,
        "average_loss_usdt":sum(t["pnl_net"] for t in losses)/len(losses) if losses else None,
        "expectancy_per_trade_usdt":sum(t["pnl_net"] for t in trades)/len(trades) if trades else None,
        "longest_consecutive_nonwinning_trades":longest
    }
    summary={"strategy":"Spot long-only sequential sweep-CHoCH-displacement-pullback; bearish PA used only as inventory exit","days":DAYS,"displacement_atr_multiple":PA_DISPLACEMENT_ATR,"sweep_lookback":PA_SWEEP_LOOKBACK,"symbols_requested":len(symbols),"symbols_with_history":len(datasets),"point_in_time_snapshot_count":len(universe_snapshots),"buy_candidates":sum(1 for e in events if e["side"]=="BUY"),"sell_exit_candidates":sum(1 for e in events if e["side"]=="SELL"),"trades":len(trades),"wins":len(wins),"losses":len(losses),"win_rate_pct":100*len(wins)/len(trades) if trades else 0,"initial_capital":INITIAL,"final_equity":portfolio,"net_pnl_usdt":portfolio-INITIAL,"net_return_pct":(portfolio/INITIAL-1)*100,"max_drawdown_pct":max_dd*100,"profit_factor":gross_win/gross_loss if gross_loss else None,"fees_total_usdt":sum(t["fees"] for t in trades),"tp1_hit_count":sum(t["tp1_hit"] for t in trades),"price_action_sell_exit_count":sum(t["exit_reason"]=="PRICE_ACTION_SELL" for t in trades),"fee_bps_per_side":FEE*10000,"slippage_bps_per_side":SLIP*10000,"risk_pct":RISK*100,"max_notional_pct":MAX_NOTIONAL*100,"portfolio_model":"single concurrent Spot position; shared equity; events chronologically sorted","universe_selection":"archived point-in-time Spot eligibility and 24h quote-volume snapshots; top N per snapshot; BTCUSDT excluded","loss_attribution":loss_attribution,"errors":errors,"diagnostic_gate_counts":gate_counts,"caveat":"Research-only. Point-in-time membership bias is mitigated only to the extent the supplied manifest is complete and accurate; no short selling; no live performance claim."}
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2))
    pd.DataFrame(trades).to_csv(OUT/"trades.csv",index=False)
    (OUT/"errors.json").write_text(json.dumps(errors,indent=2))
    print(json.dumps(summary,indent=2),flush=True)

if __name__=="__main__": main()
