#!/usr/bin/env python3
"""Independent closed-candle Price Action Pro portfolio replay. No production imports."""
from __future__ import annotations
import json, os, time, math, statistics
from pathlib import Path
from datetime import datetime, timezone, timedelta
import requests
import pandas as pd

BASE=os.getenv("BINANCE_DATA_URL","https://data-api.binance.vision")
DAYS=max(30,min(365,int(os.getenv("PA_DAYS","180"))))
MAX_SYMBOLS=max(10,min(100,int(os.getenv("PA_MAX_SYMBOLS","100"))))
FEE=float(os.getenv("PA_FEE_BPS","10"))/10000
SLIP=float(os.getenv("PA_SLIPPAGE_BPS","5"))/10000
INITIAL=float(os.getenv("PA_INITIAL_CAPITAL","1000"))
RISK=float(os.getenv("PA_RISK_PCT","1"))/100
MAX_NOTIONAL=float(os.getenv("PA_MAX_NOTIONAL_PCT","100"))/100
OUT=Path("price-action-results"); OUT.mkdir(exist_ok=True)
S=requests.Session(); S.headers.update({"User-Agent":"PriceActionProResearch/1.0"})
INTERVAL_MS=3600000
PIVOT_L=PIVOT_R=2
ATR_N=14
SWEEP_WINDOW=12
PULLBACK_WINDOW=8
MIN_VOL_RATIO=1.20
MIN_STOP_PCT=.20
MAX_STOP_PCT=6.0
TP1_R=1.8
TP2_R=2.4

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
    rows=[x for x in tickers if x.get("symbol") in allowed and not x["symbol"].startswith("BTC") and float(x.get("quoteVolume",0))>=5_000_000]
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

def atr_at(d,i):
    if i<ATR_N: return 0.0
    tr=[]
    for k in range(i-ATR_N+1,i+1):
        p=float(d.close.iloc[k-1]); h=float(d.high.iloc[k]); l=float(d.low.iloc[k])
        tr.append(max(h-l,abs(h-p),abs(l-p)))
    return sum(tr)/ATR_N

def pivots_before(d, i):
    # Only return pivots whose two right-side candles are already closed by i.
    highs=[]; lows=[]
    end=i-PIVOT_R
    for p in range(PIVOT_L,end):
        w=d.iloc[p-PIVOT_L:p+PIVOT_R+1]
        h=float(d.high.iloc[p]); l=float(d.low.iloc[p])
        if h==float(w.high.max()) and int((w.high==h).sum())==1: highs.append((p,h))
        if l==float(w.low.min()) and int((w.low==l).sum())==1: lows.append((p,l))
    return highs,lows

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

def setup_at(d,i,bias4,bias1d):
    """Sweep -> later CHoCH/displacement -> later pullback into FVG/OB."""
    atr=atr_at(d,i)
    if atr<=0 or i<80:return None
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
                displaced=body>=atr_at(d,k)*1.2 and (loc>=.70 if bullish else loc<=.30)
                if broke and displaced:
                    confirm_i=k; break
            if confirm_i is None or i<=confirm_i: continue
            # Pullback must revisit the displacement FVG or last opposing candle zone
            # and close back in trade direction. Entry is next candle OPEN.
            conf=d.iloc[confirm_i]
            prior=d.iloc[max(0,confirm_i-2)]
            if bullish:
                fvg_low=float(prior.high); fvg_high=float(conf.low)
                fvg_ok=fvg_high>fvg_low
                opposing_candles=[d.iloc[k] for k in range(max(sweep_i,confirm_i-30),confirm_i) if float(d.open.iloc[k])>float(d.close.iloc[k])]
                ob_low=float(opposing_candles[-1].low) if opposing_candles else fvg_low
                ob_high=float(opposing_candles[-1].high) if opposing_candles else fvg_high
                touched=(float(current.low)<=max(fvg_high,ob_high) and float(current.high)>=min(fvg_low,ob_low)) if (fvg_ok or opposing_candles) else False
                reclaimed=float(current.close)>float(current.open) and float(current.close)>((ob_low+ob_high)/2 if opposing_candles else (fvg_low+fvg_high)/2)
                stop=float(sw.low)-.15*atr_at(d,sweep_i)
                location_ok=float(current.close)<=(max(float(x[1]) for x in highs[-3:])+min(float(x[1]) for x in lows[-3:]))/2
                htf_ok=(bias4 in ("BULL","NEUTRAL") and bias1d in ("BULL","NEUTRAL"))
            else:
                fvg_low=float(conf.high); fvg_high=float(prior.low)
                fvg_ok=fvg_high>fvg_low
                opposing_candles=[d.iloc[k] for k in range(max(sweep_i,confirm_i-30),confirm_i) if float(d.open.iloc[k])<float(d.close.iloc[k])]
                ob_low=float(opposing_candles[-1].low) if opposing_candles else fvg_low
                ob_high=float(opposing_candles[-1].high) if opposing_candles else fvg_high
                touched=(float(current.high)>=min(fvg_low,ob_low) and float(current.low)<=max(fvg_high,ob_high)) if (fvg_ok or opposing_candles) else False
                reclaimed=float(current.close)<float(current.open) and float(current.close)<((ob_low+ob_high)/2 if opposing_candles else (fvg_low+fvg_high)/2)
                stop=float(sw.high)+.15*atr_at(d,sweep_i)
                location_ok=float(current.close)>=(max(float(x[1]) for x in highs[-3:])+min(float(x[1]) for x in lows[-3:]))/2
                htf_ok=(bias4 in ("BEAR","NEUTRAL") and bias1d in ("BEAR","NEUTRAL"))
            entry=float(current.close)
            risk=entry-stop if bullish else stop-entry
            stop_pct=risk/entry*100 if entry>0 else 999
            if not touched or not reclaimed or not location_ok or not htf_ok: continue
            if not MIN_STOP_PCT<=stop_pct<=MAX_STOP_PCT or vr<MIN_VOL_RATIO: continue
            score=5+int(fvg_ok)+int(bool(opposing_candles))+int(vr>=1.5)+int(bias4==("BULL" if bullish else "BEAR"))+int(bias1d==("BULL" if bullish else "BEAR"))
            if score<7: continue
            return {"side":side,"stop":stop,"score":score,"sweep_index":sweep_i,"choch_index":confirm_i,"volume_ratio":vr,"bias4":bias4,"bias1d":bias1d,"fvg":fvg_ok,"order_block":bool(opposing_candles)}
    return None

def simulate_trade(symbol,side,entry,stop,after,df,qty,entry_fee_rate):
    risk=entry-stop if side=="BUY" else stop-entry
    t1=entry+(1 if side=="BUY" else -1)*risk*TP1_R
    t2=entry+(1 if side=="BUY" else -1)*risk*TP2_R
    remaining=qty; realized=0.0; fees=entry*qty*entry_fee_rate
    tp1=False; exit_reason="END"; exit_price=float(df.close.iloc[-1])
    for k in range(after,len(df)):
        b=df.iloc[k]; lo=float(b.low); hi=float(b.high)
        stop_hit=(lo<=stop) if side=="BUY" else (hi>=stop)
        tp1_hit=(hi>=t1) if side=="BUY" else (lo<=t1)
        tp2_hit=(hi>=t2) if side=="BUY" else (lo<=t2)
        # Conservative intrabar ordering: if stop and target both touched, stop first.
        if stop_hit:
            px=stop*(1-SLIP if side=="BUY" else 1+SLIP)
            realized+=(px-entry)*remaining*(1 if side=="BUY" else -1)
            fees+=px*remaining*FEE; remaining=0; exit_reason="STOP"; exit_price=px; break
        if not tp1 and tp1_hit:
            part=qty*.5; px=t1*(1-SLIP if side=="BUY" else 1+SLIP)
            realized+=(px-entry)*part*(1 if side=="BUY" else -1)
            fees+=px*part*FEE; remaining-=part; tp1=True
            stop=entry # move remaining position to breakeven after TP1
        if tp1 and tp2_hit and remaining>0:
            px=t2*(1-SLIP if side=="BUY" else 1+SLIP)
            realized+=(px-entry)*remaining*(1 if side=="BUY" else -1)
            fees+=px*remaining*FEE; remaining=0; exit_reason="TP2"; exit_price=px; break
    if remaining>0:
        px=exit_price*(1-SLIP if side=="BUY" else 1+SLIP)
        realized+=(px-entry)*remaining*(1 if side=="BUY" else -1)
        fees+=px*remaining*FEE
    return realized-fees,fees,exit_reason,tp1

def main():
    end=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0)
    start=end-timedelta(days=DAYS+260)
    end_ms=int(end.timestamp()*1000); start_ms=int(start.timestamp()*1000)
    symbols,tickers=universe()
    (OUT/"universe_snapshot.json").write_text(json.dumps({"captured_at":end.isoformat(),"symbols":symbols,"selection":"current top quote-volume USDT Spot universe; BTC excluded; survivorship bias applies"},indent=2))
    print(f"UNIVERSE symbols={len(symbols)} window={DAYS}d start={start.isoformat()} end={end.isoformat()}",flush=True)
    portfolio=INITIAL; peak=INITIAL; max_dd=0.0; trades=[]; errors=[]
    cutoff=end-timedelta(days=DAYS)
    for n,symbol in enumerate(symbols,1):
        try:
            d=fetch_1h(symbol,start_ms,end_ms)
            if len(d)<DAYS*24+200: errors.append({"symbol":symbol,"error":"insufficient_history","bars":len(d)}); continue
            h4=resample_context(d,"4h"); d1=resample_context(d,"1D")
            first=int(d.open_time.searchsorted(pd.Timestamp(cutoff)))
            # Replay sequentially, only using data available at each closed 1H bar.
            i=max(first,80)
            while i<len(d)-1:
                ts=d.open_time.iloc[i]
                ix4=int(h4.open_time.searchsorted(ts,side="left"))-1
                ix1=int(d1.open_time.searchsorted(ts,side="left"))-1
                b4=market_bias(h4,ix4) if ix4>=80 else "NEUTRAL"
                b1=market_bias(d1,ix1) if ix1>=80 else "NEUTRAL"
                setup=setup_at(d,i,b4,b1)
                if not setup: i+=1; continue
                entry=float(d.open.iloc[i+1])*(1+SLIP if setup["side"]=="BUY" else 1-SLIP)
                stop=setup["stop"]
                risk=abs(entry-stop)
                if risk<=0: i+=1; continue
                equity=max(0.0,portfolio)
                risk_cash=equity*RISK
                qty=min(risk_cash/risk,equity*MAX_NOTIONAL/entry)
                if qty<=0: i+=1; continue
                pnl,fees,reason,tp1=simulate_trade(symbol,setup["side"],entry,stop,i+1,d,qty,FEE)
                portfolio+=pnl; peak=max(peak,portfolio); max_dd=max(max_dd,(peak-portfolio)/peak if peak else 0)
                trades.append({"symbol":symbol,"side":setup["side"],"signal_time":ts.isoformat(),"entry_time":d.open_time.iloc[i+1].isoformat(),"entry":entry,"stop":stop,"qty":qty,"score":setup["score"],"volume_ratio":setup["volume_ratio"],"bias4h":setup["bias4"],"bias1d":setup["bias1d"],"sweep_time":d.open_time.iloc[setup["sweep_index"]].isoformat(),"choch_time":d.open_time.iloc[setup["choch_index"]].isoformat(),"pnl_net":pnl,"fees":fees,"exit_reason":reason,"tp1_hit":tp1,"equity_after":portfolio})
                i+=1
                while i<len(d)-1 and d.open_time.iloc[i] <= pd.Timestamp(trades[-1]["entry_time"]): i+=1
            print(f"[{n}/{len(symbols)}] {symbol}: bars={len(d)} trades={sum(1 for t in trades if t['symbol']==symbol)} equity={portfolio:.2f}",flush=True)
        except Exception as e:
            errors.append({"symbol":symbol,"error":str(e)})
            print(f"[{n}/{len(symbols)}] {symbol}: ERROR {e}",flush=True)
    wins=[t for t in trades if t["pnl_net"]>0]; losses=[t for t in trades if t["pnl_net"]<=0]
    gross_win=sum(t["pnl_net"] for t in wins); gross_loss=abs(sum(t["pnl_net"] for t in losses))
    summary={"strategy":"Price Action Pro sequential sweep-CHoCH-displacement-pullback","days":DAYS,"symbols_requested":len(symbols),"symbols_with_history":len(set(t["symbol"] for t in trades)),"trades":len(trades),"wins":len(wins),"losses":len(losses),"win_rate_pct":100*len(wins)/len(trades) if trades else 0,"initial_capital":INITIAL,"final_equity":portfolio,"net_pnl_usdt":portfolio-INITIAL,"net_return_pct":(portfolio/INITIAL-1)*100,"max_drawdown_pct":max_dd*100,"profit_factor":gross_win/gross_loss if gross_loss else None,"fees_total_usdt":sum(t["fees"] for t in trades),"tp1_hit_count":sum(t["tp1_hit"] for t in trades),"fee_bps_per_side":FEE*10000,"slippage_bps_per_side":SLIP*10000,"risk_pct":RISK*100,"max_notional_pct":MAX_NOTIONAL*100,"universe_selection":"current top-volume USDT Spot symbols, BTC excluded; survivorship bias","errors":errors,"caveat":"Research-only. Current-universe historical replay has survivorship bias; results are not live performance."}
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2))
    pd.DataFrame(trades).to_csv(OUT/"trades.csv",index=False)
    (OUT/"errors.json").write_text(json.dumps(errors,indent=2))
    print(json.dumps(summary,indent=2),flush=True)

if __name__=="__main__": main()
