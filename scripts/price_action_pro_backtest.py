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

def universe():
    info=get_json(BASE+"/api/v3/exchangeInfo")
    allowed={x["symbol"] for x in info["symbols"] if x.get("status")=="TRADING" and x.get("quoteAsset")=="USDT" and x.get("isSpotTradingAllowed",True)}
    tickers=get_json(BASE+"/api/v3/ticker/24hr")
    rows=[x for x in tickers if x.get("symbol") in allowed and not x["symbol"].startswith("BTC") and float(x.get("quoteVolume",0))>=CONFIG["minimum_24h_quote_volume_usdt"]]
    rows.sort(key=lambda x:float(x["quoteVolume"]),reverse=True)
    return [x["symbol"] for x in rows[:MAX_SYMBOLS]], rows

def fetch_1h(symbol,start_ms,end_ms):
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

def setup_at(d,i,bias4,bias1d):
    """Sweep -> later CHoCH/displacement -> later pullback into FVG/OB."""
    atr=atr_at(d,i)
    if atr<=0 or i<MINIMUM_BARS:return None
    highs,lows=pivots_before(d,i)
    if len(highs)<2 or len(lows)<2:return None
    current=d.iloc[i]
    vr=volume_ratio(d,i)
    # Search for a recent sweep that occurred before the current confirmation candle.
    for side in ("BUY","SELL"):
        bullish=side=="BUY"
        for sweep_i in range(i-2,max(20,i-SWEEP_WINDOW-1),-1):
            sh,sl=pivots_before(d,sweep_i)
            pool=sl[-3:] if bullish else sh[-3:]
            if not pool: continue
            liquidity=min(x[1] for x in pool) if bullish else max(x[1] for x in pool)
            sw=d.iloc[sweep_i]
            swept=(float(sw.low)<liquidity and float(sw.close)>liquidity) if bullish else (float(sw.high)>liquidity and float(sw.close)<liquidity)
            if not swept: continue
            # The CHoCH level is the latest opposing pivot confirmed BEFORE the sweep.
            if bullish:
                opposing=[x for x in sh if x[0]<sweep_i]
                if not opposing: continue
                choch_level=opposing[-1][1]
            else:
                opposing=[x for x in sl if x[0]<sweep_i]
                if not opposing: continue
                choch_level=opposing[-1][1]
            # Require a later close-confirmed structure break with displacement.
            confirm_i=None
            for k in range(sweep_i+1,i+1):
                b=d.iloc[k]; span=float(b.high-b.low)
                body=abs(float(b.close-b.open))
                loc=(float(b.close-b.low)/span) if span>0 else .5
                broke=float(b.close)>choch_level if bullish else float(b.close)<choch_level
                displaced=body>=atr_at(d,k)*1.2 and (float(b.close)>float(b.open) and loc>=.70 if bullish else float(b.close)<float(b.open) and loc<=.30)
                if broke and displaced:
                    confirm_i=k; break
            if confirm_i is None or i<=confirm_i or i-confirm_i>PULLBACK_WINDOW: continue
            # Pullback must revisit the displacement FVG or last opposing candle zone
            # and close back in trade direction. Entry is next candle OPEN.
            conf=d.iloc[confirm_i]
            prior=d.iloc[max(0,confirm_i-2)]
            if bullish:
                fvg_low=float(prior.high); fvg_high=float(conf.low)
                fvg_ok=fvg_high>fvg_low and (fvg_high-fvg_low)>=atr*MIN_FVG_ATR_FRACTION
                opposing_candles=[d.iloc[k] for k in range(max(sweep_i,confirm_i-30),confirm_i) if float(d.open.iloc[k])>float(d.close.iloc[k])]
                ob_low=float(opposing_candles[-1].low) if opposing_candles else fvg_low
                ob_high=float(opposing_candles[-1].high) if opposing_candles else fvg_high
                if fvg_ok and opposing_candles:
                    zone_low=min(fvg_low,ob_low); zone_high=max(fvg_high,ob_high)
                elif fvg_ok:
                    zone_low,zone_high=fvg_low,fvg_high
                elif opposing_candles:
                    zone_low,zone_high=ob_low,ob_high
                else:
                    zone_low=zone_high=0.0
                touched=(float(current.low)<=zone_high and float(current.high)>=zone_low) if (fvg_ok or opposing_candles) else False
                reclaimed=float(current.close)>float(current.open) and float(current.close)>(zone_low+zone_high)/2
                stop=float(sw.low)-.15*atr_at(d,sweep_i)
                location_ok=float(current.close)<=(max(float(x[1]) for x in highs[-3:])+min(float(x[1]) for x in lows[-3:]))/2
                htf_direction="BULL"
            else:
                fvg_low=float(conf.high); fvg_high=float(prior.low)
                fvg_ok=fvg_high>fvg_low and (fvg_high-fvg_low)>=atr*MIN_FVG_ATR_FRACTION
                opposing_candles=[d.iloc[k] for k in range(max(sweep_i,confirm_i-30),confirm_i) if float(d.open.iloc[k])<float(d.close.iloc[k])]
                ob_low=float(opposing_candles[-1].low) if opposing_candles else fvg_low
                ob_high=float(opposing_candles[-1].high) if opposing_candles else fvg_high
                zone_low=min(fvg_low,ob_low); zone_high=max(fvg_high,ob_high)
                touched=(float(current.high)>=zone_low and float(current.low)<=zone_high) if (fvg_ok or opposing_candles) else False
                reclaimed=float(current.close)<float(current.open) and float(current.close)<(zone_low+zone_high)/2
                stop=float(sw.high)+.15*atr_at(d,sweep_i)
                location_ok=float(current.close)>=(max(float(x[1]) for x in highs[-3:])+min(float(x[1]) for x in lows[-3:]))/2
                htf_direction="BEAR"
            entry=float(current.close)
            risk=entry-stop if bullish else stop-entry
            stop_pct=risk/entry*100 if entry>0 else 999
            if not touched or not reclaimed: continue
            if not MIN_STOP_PCT<=stop_pct<=MAX_STOP_PCT: continue
            obstacles=[float(x[1]) for x in (highs if bullish else lows)]
            obstacle=min((x for x in obstacles if x>entry),default=None) if bullish else max((x for x in obstacles if x<entry),default=None)
            if obstacle is not None:
                room_r=(obstacle-entry)/risk if bullish else (entry-obstacle)/risk
                if room_r<MIN_ROOM_R: continue
            aligned=sum(1 for bias in (bias4,bias1d) if bias==htf_direction)
            equal_pool=equal_liquidity_pool(lows if bullish else highs,atr)
            candle_ok=candle_pattern_evidence(current,bullish)
            volume_ok=vr>=MIN_VOL_RATIO
            score=5+int(fvg_ok)+int(bool(opposing_candles))+int(equal_pool)+int(candle_ok)+int(volume_ok)+int(location_ok)+aligned
            if score<MIN_SCORE: continue
            return {"side":side,"stop":stop,"score":score,"sweep_index":sweep_i,"choch_index":confirm_i,"volume_ratio":vr,"bias4":bias4,"bias1d":bias1d,"fvg":fvg_ok,"order_block":bool(opposing_candles)}
    return None

def simulate_trade(symbol,entry,stop,after,df,sell_signal_indices,qty):
    """Long-only Spot trade; bearish PA signal closes inventory, never opens a short."""
    risk=entry-stop
    t1=entry+risk*TP1_R; t2=entry+risk*TP2_R
    remaining=qty; realized=0.0; fees=entry*qty*FEE
    tp1=False; exit_reason="END"; exit_price=float(df.close.iloc[-1]); exit_index=len(df)-1
    for k in range(after,len(df)):
        b=df.iloc[k]; lo=float(b.low); hi=float(b.high)
        if k in sell_signal_indices and k+1<len(df):
            px=float(df.open.iloc[k+1])*(1-SLIP)
            realized+=(px-entry)*remaining
            fees+=px*remaining*FEE; remaining=0
            exit_reason="PRICE_ACTION_SELL"; exit_price=px; exit_index=k+1
            break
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
    if remaining>0:
        px=exit_price*(1-SLIP)
        realized+=(px-entry)*remaining
        fees+=px*remaining*FEE
    return realized-fees,fees,exit_reason,tp1,exit_index

def main():
    end=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0)
    start=end-timedelta(days=DAYS+260)
    end_ms=int(end.timestamp()*1000); start_ms=int(start.timestamp()*1000)
    symbols,tickers=universe()
    (OUT/"universe_snapshot.json").write_text(json.dumps({"captured_at":end.isoformat(),"symbols":symbols,"selection":"current top quote-volume USDT Spot universe; BTC excluded; survivorship bias applies"},indent=2))
    print(f"UNIVERSE symbols={len(symbols)} window={DAYS}d start={start.isoformat()} end={end.isoformat()}",flush=True)
    datasets={}; events=[]; errors=[]; sell_alerts={}
    cutoff=pd.Timestamp(end-timedelta(days=DAYS))
    for n,symbol in enumerate(symbols,1):
        try:
            d=fetch_1h(symbol,start_ms,end_ms)
            if len(d)<DAYS*24+200:
                errors.append({"symbol":symbol,"error":"insufficient_history","bars":len(d)}); continue
            h4=resample_context(d,"4h"); d1=resample_context(d,"1D")
            first=int(d.open_time.searchsorted(cutoff))
            sells=set(); seen=set()
            for i in range(max(first,MINIMUM_BARS),len(d)-1):
                ts=d.open_time.iloc[i]
                ix4=int(h4.open_time.searchsorted(ts,side="left"))-1
                ix1=int(d1.open_time.searchsorted(ts,side="left"))-1
                b4=market_bias(h4,ix4) if ix4>=MINIMUM_BARS else "NEUTRAL"
                b1=market_bias(d1,ix1) if ix1>=MINIMUM_BARS else "NEUTRAL"
                setup=setup_at(d,i,b4,b1)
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
    summary={"strategy":"Spot long-only sequential sweep-CHoCH-displacement-pullback; bearish PA used only as inventory exit","days":DAYS,"symbols_requested":len(symbols),"symbols_with_history":len(datasets),"buy_candidates":sum(1 for e in events if e["side"]=="BUY"),"sell_exit_candidates":sum(1 for e in events if e["side"]=="SELL"),"trades":len(trades),"wins":len(wins),"losses":len(losses),"win_rate_pct":100*len(wins)/len(trades) if trades else 0,"initial_capital":INITIAL,"final_equity":portfolio,"net_pnl_usdt":portfolio-INITIAL,"net_return_pct":(portfolio/INITIAL-1)*100,"max_drawdown_pct":max_dd*100,"profit_factor":gross_win/gross_loss if gross_loss else None,"fees_total_usdt":sum(t["fees"] for t in trades),"tp1_hit_count":sum(t["tp1_hit"] for t in trades),"price_action_sell_exit_count":sum(t["exit_reason"]=="PRICE_ACTION_SELL" for t in trades),"fee_bps_per_side":FEE*10000,"slippage_bps_per_side":SLIP*10000,"risk_pct":RISK*100,"max_notional_pct":MAX_NOTIONAL*100,"portfolio_model":"single concurrent Spot position; shared equity; events chronologically sorted","universe_selection":"current top-volume USDT Spot symbols, BTC excluded; survivorship bias","errors":errors,"caveat":"Research-only. Current-universe historical replay has survivorship bias; no short selling; no live performance claim."}
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2))
    pd.DataFrame(trades).to_csv(OUT/"trades.csv",index=False)
    (OUT/"errors.json").write_text(json.dumps(errors,indent=2))
    print(json.dumps(summary,indent=2),flush=True)

if __name__=="__main__": main()
