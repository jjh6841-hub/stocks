#!/usr/bin/env python3
"""
GitHub Actions에서 10분마다 실행 → public/market-data.json 저장
CORS 없이 서버에서 직접 Yahoo Finance·CoinGecko 등 호출
"""
import json, os, sys, time
from datetime import datetime, timezone, timedelta

import requests
import yfinance as yf
import feedparser
from deep_translator import GoogleTranslator
try:
    from pykrx import stock as pkstock
    _HAS_PYKRX = True
except ImportError:
    _HAS_PYKRX = False

OUT = os.path.join(os.path.dirname(__file__), '..', 'public', 'market-data.json')

# ── 지수 ATH ─────────────────────────────────────────────────
# 아래 ath는 수집 실패 시 쓰는 fallback 값 (2026-12-11 실측 역대 최고가).
# 정상 수집 시에는 매 실행마다 period='max' 전체 일봉의 최고가로 자동 갱신된다.
ATH_SYMBOLS = ['^KS11', '^KQ11', '^GSPC', '^IXIC', '^DJI', '^N225', '000001.SS', '^GDAXI']

# ── 심볼 정의 ────────────────────────────────────────────────
SYMBOLS = {
    '^KS11':     {'sym':'KOSPI',  'name':'KOSPI',      'type':'index', 'ath':9385.59},
    '^KQ11':     {'sym':'KOSDAQ', 'name':'KOSDAQ',     'type':'index', 'ath':1229.42},
    '^GSPC':     {'sym':'SPX',    'name':'S&P 500',    'type':'index', 'ath':7844.52},
    '^IXIC':     {'sym':'NDX',    'name':'NASDAQ',     'type':'index', 'ath':27722.75},
    '^DJI':      {'sym':'DJI',    'name':'DOW',        'type':'index', 'ath':54744.33},
    '^N225':     {'sym':'N225',   'name':'니케이225',   'type':'index', 'ath':72831.73},
    '000001.SS': {'sym':'SSEC',   'name':'상해종합',    'type':'index', 'ath':6124.04},
    '^GDAXI':    {'sym':'DAX',    'name':'DAX',        'type':'index', 'ath':27001.67},
    'GC=F':  {'sym':'GOLD',  'name':'금',      'type':'commodity','unit':'USD/oz',    'icon':'🥇'},
    'SI=F':  {'sym':'SILVER','name':'은',      'type':'commodity','unit':'USD/oz',    'icon':'🥈'},
    'CL=F':  {'sym':'WTI',   'name':'WTI원유', 'type':'commodity','unit':'USD/bbl',   'icon':'🛢️'},
    'BZ=F':  {'sym':'BRENT', 'name':'브렌트유','type':'commodity','unit':'USD/bbl',   'icon':'⛽'},
    'NG=F':  {'sym':'NG',    'name':'천연가스','type':'commodity','unit':'USD/MMBtu', 'icon':'🔥'},
    'HG=F':  {'sym':'CU',    'name':'구리',    'type':'commodity','unit':'USD/lb',    'icon':'🔶'},
    'XLK':  {'sym':'XLK',  'name':'AI·테크','type':'etf'},
    'ITA':  {'sym':'ITA',  'name':'방산',    'type':'etf'},
    'SOXX': {'sym':'SOXX', 'name':'반도체',  'type':'etf'},
    'IBB':  {'sym':'IBB',  'name':'바이오',  'type':'etf'},
    'XLE':  {'sym':'XLE',  'name':'에너지',  'type':'etf'},
    'NVDA': {'sym':'NVDA','name':'엔비디아',       'type':'stock'},
    'MSFT': {'sym':'MSFT','name':'마이크로소프트',  'type':'stock'},
    'GOOGL':{'sym':'GOOGL','name':'알파벳',        'type':'stock'},
    'LMT':  {'sym':'LMT', 'name':'록히드마틴',     'type':'stock'},
    'RTX':  {'sym':'RTX', 'name':'레이시온',       'type':'stock'},
    'TSM':  {'sym':'TSM', 'name':'TSMC',           'type':'stock'},
    'ASML': {'sym':'ASML','name':'ASML',           'type':'stock'},
    'AMD':  {'sym':'AMD', 'name':'AMD',            'type':'stock'},
    'MRNA': {'sym':'MRNA','name':'모더나',          'type':'stock'},
    'REGN': {'sym':'REGN','name':'리제네론',        'type':'stock'},
    'XOM':  {'sym':'XOM', 'name':'엑슨모빌',       'type':'stock'},
    'CVX':  {'sym':'CVX', 'name':'쉐브론',         'type':'stock'},
    '000660.KS':{'sym':'000660','name':'SK하이닉스',        'type':'stock'},
    '012450.KS':{'sym':'012450','name':'한화에어로스페이스', 'type':'stock'},
    '047810.KS':{'sym':'047810','name':'한국항공우주',      'type':'stock'},
    '005930.KS':{'sym':'005930','name':'삼성전자',          'type':'stock'},
    '207940.KS':{'sym':'207940','name':'삼성바이오로직스',  'type':'stock'},
    '068270.KS':{'sym':'068270','name':'셀트리온',          'type':'stock'},
    '096770.KS':{'sym':'096770','name':'SK이노베이션',      'type':'stock'},
}

MIN_QUOTES = 20   # 이보다 적게 수집되면 실패로 보고 배포를 막는다

TRUMP_KW = ['trump','tariff','trade war','white house','truth social','관세','트럼프']
ALERT_KW = ['fed','fomc','interest rate','cpi','inflation','recession','war','crash','금리','연준']

def score(title: str):
    t = title.lower()
    is_trump = any(k in t for k in TRUMP_KW)
    neg = sum(1 for k in ['fall','drop','crash','plunge','fear','war','sanction','하락','급락','위기'] if k in t)
    pos = sum(1 for k in ['rise','rally','surge','gain','record','상승','급등','호재'] if k in t)
    cat = 'trump' if is_trump else \
          'crypto' if any(k in t for k in ['bitcoin','crypto','btc','eth','코인']) else \
          'tech' if any(k in t for k in ['nvidia','semiconductor','반도체','tsmc','hbm']) else \
          'energy' if any(k in t for k in ['oil','crude','opec','원유']) else \
          'korea' if any(k in t for k in ['kospi','samsung','삼성','korea','한국']) else \
          'earnings' if any(k in t for k in ['earnings','실적','revenue']) else 'macro'
    sentiment = 'negative' if neg > pos else 'positive' if pos > neg else 'neutral'
    sc = (40 if is_trump else 0) + neg * 5 + pos * 3 + sum(10 for k in ALERT_KW if k in t)
    return {'category': cat, 'sentiment': sentiment, 'isTrump': is_trump, 'score': sc}


def _quote_from_hist(sym, hist):
    """일봉 DataFrame → quote dict (실패 시 None)."""
    if hist is None or hist.empty:
        return None
    closes = hist['Close'].dropna()
    if len(closes) < 2:
        return None
    cur  = float(closes.iloc[-1])
    prev = float(closes.iloc[-2])
    chg  = cur - prev
    pct  = chg / prev * 100 if prev else 0
    highs = hist['High'].dropna()
    lows  = hist['Low'].dropna()
    return {
        **SYMBOLS.get(sym, {}),
        'price':     round(cur, 4),
        'change':    round(chg, 4),
        'changePct': round(pct, 4),
        'high52w':   round(float(highs.max()), 4) if not highs.empty else 0,
        'low52w':    round(float(lows.min()), 4)  if not lows.empty else 0,
    }


def fetch_quotes():
    result = {}
    syms = list(SYMBOLS.keys())
    BATCH = 15
    for i in range(0, len(syms), BATCH):
        batch = syms[i:i+BATCH]
        try:
            raw = yf.download(batch, period='1y', interval='1d',
                              progress=False, auto_adjust=True,
                              group_by='ticker' if len(batch)>1 else None)
            for sym in batch:
                try:
                    q = _quote_from_hist(sym, raw[sym] if len(batch) > 1 else raw)
                    if not q:
                        continue
                    result[sym] = q
                    print(f"  ✓ {sym}: {q['price']:.2f} ({q['changePct']:+.2f}%)", file=sys.stderr)
                except Exception as e:
                    print(f"  ✗ {sym}: {e}", file=sys.stderr)
        except Exception as e:
            print(f"  Batch error [{i}]: {e}", file=sys.stderr)
        time.sleep(1)

    # 배치에서 빠진 심볼은 개별 재시도 (yfinance가 간헐적으로 한 종목만 비우는 경우 대응)
    for attempt in range(1, 3):
        missing = [s for s in syms if s not in result]
        if not missing:
            break
        print(f"  ↻ 누락 {len(missing)}개 재시도({attempt}/2): {', '.join(missing)}", file=sys.stderr)
        for sym in missing:
            try:
                hist = yf.Ticker(sym).history(period='1y', interval='1d', auto_adjust=True)
                q = _quote_from_hist(sym, hist)
                if q:
                    result[sym] = q
                    print(f"  ✓ {sym} (재시도): {q['price']:.2f} ({q['changePct']:+.2f}%)", file=sys.stderr)
            except Exception as e:
                print(f"  ✗ {sym} 재시도 실패: {e}", file=sys.stderr)
            time.sleep(0.5)

    return result


def fetch_all_time_highs(symbols=None):
    """지수별 역대 최고가 — period='max' 전체 일봉 High 최대값.

    하드코딩 상수를 매 실행마다 실제 이력으로 덮어써서, 지수가 신고가를
    경신해도 ATH가 현재가보다 낮아지는 일이 생기지 않게 한다.
    """
    aths = {}
    for sym in (symbols or ATH_SYMBOLS):
        try:
            hist = yf.Ticker(sym).history(period='max', interval='1d', auto_adjust=True)
            if hist is None or hist.empty:
                print(f"  ✗ ATH {sym}: 데이터 없음", file=sys.stderr)
                continue
            highs = hist['High'].dropna() if 'High' in hist.columns else hist['Close'].dropna()
            if highs.empty:
                print(f"  ✗ ATH {sym}: 고가 데이터 없음", file=sys.stderr)
                continue
            val = float(highs.max())
            if val > 0:
                aths[sym] = round(val, 2)
                print(f"  ✓ ATH {sym}: {val:,.2f} ({hist.index[0].date()}~)", file=sys.stderr)
        except Exception as e:
            print(f"  ✗ ATH {sym}: {e}", file=sys.stderr)
        time.sleep(0.3)
    return aths


def apply_aths(quotes, aths):
    """지수 quote에 ath를 붙인다 (ATH ≥ 현재가 · 52주 고점 보장)."""
    for sym, q in quotes.items():
        if q.get('type') != 'index':
            continue
        cands = [float(SYMBOLS.get(sym, {}).get('ath') or 0),
                 float(aths.get(sym) or 0),
                 float(q.get('high52w') or 0),
                 float(q.get('price') or 0)]
        ath = max(cands)
        if ath > 0:
            q['ath'] = round(ath, 2)


def fetch_crypto():
    try:
        r = requests.get(
            'https://api.coingecko.com/api/v3/coins/markets'
            '?vs_currency=usd&ids=bitcoin,ethereum,solana,ripple,binancecoin'
            '&order=market_cap_desc&price_change_percentage=24h', timeout=15)
        return r.json() if r.ok else []
    except Exception as e:
        print(f"Crypto: {e}", file=sys.stderr); return []


def fetch_forex():
    try:
        r = requests.get('https://open.er-api.com/v6/latest/USD', timeout=10)
        return r.json().get('rates', {}) if r.ok else {}
    except Exception as e:
        print(f"Forex: {e}", file=sys.stderr); return {}


def fetch_fear_greed():
    try:
        r = requests.get('https://api.alternative.me/fng/?limit=1', timeout=8)
        if r.ok:
            d = r.json()['data'][0]
            return {'value': int(d['value']), 'label': d['value_classification']}
    except Exception as e:
        print(f"F&G: {e}", file=sys.stderr)
    return {'value': 35, 'label': 'Fear'}


_translator = GoogleTranslator(source='auto', target='ko')

def is_korean(text: str) -> bool:
    return any('\uAC00' <= c <= '\uD7A3' for c in text)

def translate_title(title: str) -> str:
    if is_korean(title):
        return title
    try:
        result = _translator.translate(title)
        return result if result else title
    except Exception as e:
        print(f"  번역 실패: {e}", file=sys.stderr)
        return title


def fetch_rss(url, source, n=7):
    items = []
    try:
        feed = feedparser.parse(url)
        for e in feed.entries[:n]:
            title_orig = (e.get('title') or '').strip()
            if not title_orig: continue
            pub = e.get('published_parsed')
            if pub:
                from time import mktime
                dt = datetime.fromtimestamp(mktime(pub), tz=timezone.utc)
                d = int((datetime.now(timezone.utc) - dt).total_seconds() / 60)
                t = f'{d}분 전' if d < 60 else f'{d//60}시간 전' if d < 1440 else dt.strftime('%m/%d')
            else:
                t = '—'
            meta = score(title_orig)
            title_ko = translate_title(title_orig)
            items.append({'id': abs(hash(title_orig)) % 10_000_000,
                          'title': title_ko, 'titleOrig': title_orig,
                          'source': source, 'time': t,
                          'url': e.get('link','#'), **meta})
    except Exception as ex:
        print(f"RSS {source}: {ex}", file=sys.stderr)
    return items


def fetch_investor_trading():
    """투자자별 순매수/순매도 TOP10 — KRX OTP → Naver Finance 순으로 시도"""

    UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
          'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36')

    # KST 기준 최근 평일 3개
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    candidate_dates = []
    for delta in range(1, 14):
        dt = kst_now - timedelta(days=delta)
        if dt.weekday() < 5:
            candidate_dates.append(dt.strftime('%Y%m%d'))
        if len(candidate_dates) >= 3:
            break

    # ── 전략 1: KRX OTP 파일 다운로드 ─────────────────────────
    try:
        result = _krx_otp_download(candidate_dates, UA)
        if result:
            print(f"  ✓ KRX OTP 성공: {result.get('date')}", file=sys.stderr)
            return result
    except Exception as e:
        print(f"  KRX OTP 전략 오류: {e}", file=sys.stderr)

    # ── 전략 2: Naver Finance 스크래핑 ───────────────────────
    try:
        result = _naver_investor(candidate_dates, UA)
        if result:
            print(f"  ✓ Naver 스크래핑 성공", file=sys.stderr)
            return result
    except Exception as e:
        print(f"  Naver 전략 오류: {e}", file=sys.stderr)

    print("  투자자 거래: 모든 소스 실패", file=sys.stderr)
    return {}


def _krx_otp_download(dates, UA):
    """KRX OTP 시스템: GenerateOTP → file.krx.co.kr/download.cmd"""
    import io, csv as csvmod
    OTP_URL = 'http://data.krx.co.kr/contents/COM/GenerateOTP.cmd'
    DL_URL  = 'http://file.krx.co.kr/download.cmd'
    HDR = {
        'User-Agent': UA,
        'Referer': 'http://data.krx.co.kr/contents/MDC/MDI/mdiLoader/index.cmd?menuId=MDC0201020302',
    }
    inv_codes = {'외국인':'9000','기관':'9100','연기금':'9200','개인':'1000'}

    for date_str in dates:
        print(f"  KRX OTP 시도: {date_str}", file=sys.stderr)
        inv_result = {}

        for label, code in inv_codes.items():
            otp_params = {
                'name': 'fileDown',
                'url':  'dbms/MDC/STAT/standard/MDCSTAT02401',
                'locale':       'ko_KR',
                'mktId':        'STK',
                'invstTpCd':    code,
                'strtDd':       date_str,
                'endDd':        date_str,
                'share':        '1',
                'money':        '1',
                'csvxls_isNo':  'true',
            }
            try:
                r_otp = requests.post(OTP_URL, data=otp_params, headers=HDR, timeout=15)
                otp = r_otp.text.strip()
                print(f"    OTP {label}: status={r_otp.status_code} val={otp[:40]!r}", file=sys.stderr)

                if 'LOGOUT' in otp or len(otp) < 10:
                    print(f"    → geo-blocked, 전략1 중단", file=sys.stderr)
                    return None  # 해외 IP 차단 → 다음 전략으로

                r_dl = requests.post(DL_URL, data={'code': otp}, headers=HDR, timeout=20)
                print(f"    DL {label}: status={r_dl.status_code} len={len(r_dl.content)}", file=sys.stderr)

                if not r_dl.ok or len(r_dl.content) < 100:
                    continue

                # CSV 파싱 (EUC-KR 인코딩)
                try:
                    text = r_dl.content.decode('euc-kr', errors='replace')
                    reader = csvmod.DictReader(io.StringIO(text))
                    rows = list(reader)
                    if not rows:
                        continue
                    keys = list(rows[0].keys())
                    print(f"    CSV {label}: {len(rows)} rows | cols={keys[:6]}", file=sys.stderr)

                    # 컬럼 자동 탐지
                    def find_col(keywords, row_keys):
                        for kw in keywords:
                            for k in row_keys:
                                if kw in k:
                                    return k
                        return None

                    net_col  = find_col(['순매수거래대금','순매수금액','순매수'], keys)
                    name_col = find_col(['종목명','ISU_ABBRV','종목 명'], keys)
                    code_col = find_col(['단축코드','종목코드','ISU_SRT_CD','ISU_CD'], keys)

                    if not (net_col and name_col):
                        print(f"    컬럼 탐지 실패: net={net_col} name={name_col}", file=sys.stderr)
                        continue

                    def to_int(v):
                        try: return int(str(v).replace(',','').strip())
                        except: return 0

                    parsed = [{'code': r.get(code_col,''), 'name': r.get(name_col,'').strip(),
                               'val': to_int(r.get(net_col, 0))} for r in rows if r.get(name_col)]
                    parsed.sort(key=lambda x: x['val'], reverse=True)
                    inv_result[label] = {
                        'buy':  [{'code': x['code'], 'name': x['name'], 'amount':  x['val']}
                                 for x in parsed if x['val'] > 0][:10],
                        'sell': [{'code': x['code'], 'name': x['name'], 'amount': -x['val']}
                                 for x in reversed(parsed) if x['val'] < 0][:10],
                    }
                    print(f"    ✓ {label}: buy={len(inv_result[label]['buy'])} sell={len(inv_result[label]['sell'])}", file=sys.stderr)
                except Exception as e:
                    print(f"    CSV 파싱 오류 {label}: {e}", file=sys.stderr)

            except Exception as e:
                print(f"    OTP 요청 오류 {label}: {e}", file=sys.stderr)

        if inv_result:
            return {'date': date_str, 'data': inv_result}

    return None


def _naver_investor(dates, UA):
    """Naver Finance 스크래핑 (확인된 URL 사용).

    외국인: sise_market_sum.nhn?field=7 → 외국인비율 기준 정렬
      headers: ['N','종목명','현재가','전일비','등락률','액면가','시가총액','상장주식수','외국인비율',...]
      외국인비율 col idx = 8 (td 기준)
    거래대금 상위: sise_quant.nhn → 거래대금 col idx = 5
    """
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        print("  beautifulsoup4 없음", file=sys.stderr)
        return None

    HDR = {'User-Agent': UA, 'Accept-Language': 'ko-KR,ko;q=0.9',
           'Referer': 'https://finance.naver.com/'}

    date_str = dates[0] if dates else ''
    inv_result = {}

    # ── A: 외국인비율 상위 (field=7 or 8 시도) ───────────────────
    frgn_entries = []
    for field_val in ['7', '8']:
        try:
            url = f'https://finance.naver.com/sise/sise_market_sum.nhn?sosok=0&field={field_val}'
            r = requests.get(url, headers=HDR, timeout=12)
            r.encoding = 'euc-kr'
            soup = BeautifulSoup(r.text, 'lxml')
            t = soup.find('title')
            print(f"  market_sum field={field_val}: {r.status_code} title={t.text.strip() if t else '?'}", file=sys.stderr)
            if not r.ok:
                continue
            table = soup.find('table', class_='type_2')
            if not table:
                continue
            entries, dbg = [], False
            for row in table.find_all('tr'):
                cols = row.find_all('td')
                if len(cols) < 9:
                    continue
                a = row.find('a', href=lambda h: h and 'code=' in h)
                if not a:
                    continue
                code = a['href'].split('code=')[-1].split('&')[0].strip()
                name = a.text.strip()
                if not name:
                    continue
                if not dbg:
                    print(f"  market_sum field={field_val} row: {[c.text.strip() for c in cols[:10]]}", file=sys.stderr)
                    dbg = True
                # 외국인비율 = col[8]
                try:
                    pct = float(cols[8].text.strip().replace(',','') or '0')
                    amount = int(pct * 100)  # 52.34% → 5234
                except:
                    amount = 0
                entries.append({'code': code, 'name': name, 'amount': amount})
            if entries:
                # 내림차순 정렬 (field 정렬 안 됐을 경우 대비)
                entries.sort(key=lambda x: x['amount'], reverse=True)
                frgn_entries = entries
                print(f"  외국인비율 상위 (field={field_val}): {len(entries)} 종목 top={entries[0] if entries else None}", file=sys.stderr)
                break
        except Exception as e:
            print(f"  market_sum field={field_val} 오류: {e}", file=sys.stderr)

    if frgn_entries:
        inv_result['외국인'] = {'buy': frgn_entries[:10], 'sell': []}

    # ── B: 거래대금 상위 — 기관/개인 대체 ───────────────────────
    try:
        r = requests.get('https://finance.naver.com/sise/sise_quant.nhn?sosok=0',
                         headers=HDR, timeout=12)
        r.encoding = 'euc-kr'
        soup = BeautifulSoup(r.text, 'lxml')
        table = soup.find('table', class_='type_2')
        if table:
            entries, dbg = [], False
            for row in table.find_all('tr'):
                cols = row.find_all('td')
                if len(cols) < 6:
                    continue
                a = row.find('a', href=lambda h: h and 'code=' in h)
                if not a:
                    continue
                code = a['href'].split('code=')[-1].split('&')[0].strip()
                name = a.text.strip()
                if not name:
                    continue
                if not dbg:
                    print(f"  sise_quant row: {[c.text.strip() for c in cols[:7]]}", file=sys.stderr)
                    dbg = True
                try:
                    amount = int(cols[5].text.strip().replace(',',''))
                except:
                    amount = 0
                entries.append({'code': code, 'name': name, 'amount': amount})
            if entries:
                print(f"  거래대금 상위: {len(entries)} 종목 non-zero={sum(1 for e in entries if e['amount']>0)}", file=sys.stderr)
                for label in ['기관', '개인']:
                    inv_result[label] = {'buy': entries[:10], 'sell': []}
                if '외국인' not in inv_result:
                    inv_result['외국인'] = {'buy': entries[:10], 'sell': []}
    except Exception as e:
        print(f"  sise_quant 오류: {e}", file=sys.stderr)

    if inv_result:
        return {'date': date_str, 'data': inv_result,
                'note': 'Naver Finance (KRX 해외IP 차단)'}
    return None


def main():
    print(f"\n{'='*50}", file=sys.stderr)
    print(f"Market data fetch: {datetime.now().isoformat()}", file=sys.stderr)

    quotes   = fetch_quotes()
    apply_aths(quotes, fetch_all_time_highs())
    crypto   = fetch_crypto()
    forex    = fetch_forex()
    fg       = fetch_fear_greed()
    investor = fetch_investor_trading()

    news = []
    for url, src in [
        ('https://feeds.reuters.com/reuters/businessNews',                                                          'Reuters'),
        ('https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114',                   'CNBC'),
        ('https://feeds.bbci.co.uk/news/business/rss.xml',                                                        'BBC'),
        ('https://news.google.com/rss/search?q=trump+tariff+trade&hl=en&gl=US&ceid=US:en',                       'Google/트럼프'),
        ('https://news.google.com/rss/search?q=fed+interest+rate+inflation&hl=en&gl=US&ceid=US:en',              'Google/Fed'),
        ('https://news.google.com/rss/search?q=kospi+samsung+반도체&hl=ko&gl=KR&ceid=KR:ko',                    'Google/한국'),
    ]:
        news.extend(fetch_rss(url, src))

    seen, uniq = set(), []
    for n in sorted(news, key=lambda x: -x['score']):
        if n['id'] not in seen:
            seen.add(n['id']); uniq.append(n)

    # 수집 실패 시 빈/깨진 파일로 라이브 사이트를 덮어쓰지 않는다:
    # 기존 market-data.json을 남겨 둔 채 비정상 종료 → 워크플로가 배포를 중단한다.
    if len(quotes) < MIN_QUOTES:
        print(f"✗ 수집 실패: quotes {len(quotes)}개 (최소 {MIN_QUOTES}개 필요)", file=sys.stderr)
        print(f"  → 기존 {OUT} 를 그대로 두고 배포를 중단합니다", file=sys.stderr)
        sys.exit(1)
    missing = [s for s in ATH_SYMBOLS if s not in quotes]
    if missing:
        print(f"  ⚠ 누락된 지수: {', '.join(missing)}", file=sys.stderr)

    data = {
        'updatedAt':       datetime.now(timezone.utc).isoformat(),
        'quotes':          quotes,
        'crypto':          crypto,
        'forex':           forex,
        'fearGreed':       fg,
        'news':            uniq[:30],
        'investorTrading': investor,
    }

    os.makedirs(os.path.dirname(os.path.abspath(OUT)), exist_ok=True)
    tmp = OUT + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, OUT)   # 원자적 교체 — 쓰다 만 파일이 남지 않는다
    print(f"Saved {len(quotes)} quotes, {len(crypto)} coins, {len(uniq)} news → {OUT}", file=sys.stderr)


if __name__ == '__main__':
    main()
