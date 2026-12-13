#!/usr/bin/env python3
"""
GitHub Actions에서 평일 2시간마다 실행 → public/market-data.json 저장
CORS 없이 서버에서 직접 Yahoo Finance·CoinGecko 등 호출
"""
import json, os, sys, time
from datetime import datetime, timezone

import requests
import yfinance as yf
import feedparser
from deep_translator import GoogleTranslator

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


# ── 뉴스 번역 ────────────────────────────────────────────────
# 증상: 실행마다 14건 내외가 'Server Error: You made too many requests ...
#       allowed to make 5 requests per second' 로 실패해 영문 제목이 그대로 노출됐다.
# 원인: (a) 40여 건을 쉬지 않고 제목 하나당 한 요청씩 던졌고,
#       (b) GitHub Actions 러너 IP는 여러 작업이 함께 쓰는 대역이라 Google 번역의
#           초당 한도가 이미 소진된 경우가 많다 (deep-translator 의 /m 엔드포인트).
# 대응:
#   1) 제목을 줄바꿈으로 이어 한 요청에 여러 건을 담아 번역한다.
#      응답도 줄 단위로 돌아오므로 줄 수가 맞으면 그대로 매핑한다 (30건 → 2요청 안팎).
#   2) 요청 사이 최소 간격(초당 ~3건)을 두고, 429면 지수 백오프(2·4·8·16초)로 재시도.
#   3) 그래도 안 되면 deep-translator(/m) → MyMemory 순으로 대체 경로를 시도한다.
#   4) 한도 초과가 계속 이어지면 이번 실행만 원문 제목을 쓰고, 다음 실행에서 다시 시도한다.
TRANSLATE_MIN_INTERVAL = 0.3    # 초 (초당 최대 3요청)
TRANSLATE_MAX_RETRY    = 4
TRANSLATE_GIVE_UP      = 6      # 연속 6회 실패 → 이번 실행 번역 중단
TRANSLATE_BATCH_CHARS  = 1500   # 한 요청에 담을 제목 글자 수 합
GTX_URL                = 'https://translate.googleapis.com/translate_a/single'
GTX_HDR = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                   'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'),
    'Accept': 'application/json',
}

_translator        = GoogleTranslator(source='auto', target='ko')   # 대체 경로 1
_last_translate_at = 0.0
_trans_streak      = 0
_trans_disabled    = False


class _RateLimited(Exception):
    """번역 서비스 한도 초과(429/403)."""


class _LineMismatch(Exception):
    """배치 번역 결과의 줄 수가 요청과 맞지 않음."""


def is_korean(text: str) -> bool:
    return any('\uAC00' <= c <= '\uD7A3' for c in text)


def _is_rate_limited(err) -> bool:
    m = str(err).lower()
    return 'too many requests' in m or '429' in m


def _throttle():
    """요청 사이 최소 간격 유지."""
    global _last_translate_at
    gap = TRANSLATE_MIN_INTERVAL - (time.monotonic() - _last_translate_at)
    if gap > 0:
        time.sleep(gap)
    _last_translate_at = time.monotonic()


def _gtx_request(text: str, timeout: int = 15) -> str:
    """translate.googleapis.com(gtx) 1회 호출 → 번역문(줄바꿈 보존)."""
    r = requests.get(GTX_URL, params={'client': 'gtx', 'sl': 'auto', 'tl': 'ko',
                                      'dt': 't', 'q': text},
                     headers=GTX_HDR, timeout=timeout)
    if r.status_code in (403, 429):
        raise _RateLimited(f'HTTP {r.status_code}')
    if r.status_code != 200:
        raise RuntimeError(f'HTTP {r.status_code}')
    r.encoding = 'utf-8'
    data = r.json()
    segments = (data[0] or []) if isinstance(data, list) and data else []
    return ''.join(seg[0] for seg in segments if seg and seg[0])


def _gtx_translate_lines(titles):
    """여러 제목을 한 요청으로 번역 → 제목과 같은 순서의 리스트.

    번역 결과가 문장 단위로 쪼개져도 줄바꿈은 유지되므로, 줄 수가 요청과
    다르면 오매핑을 피하려고 _LineMismatch 를 올린다.
    """
    lines = [l.strip() for l in _gtx_request('\n'.join(titles)).splitlines() if l.strip()]
    if len(lines) != len(titles):
        raise _LineMismatch(f'{len(titles)}건 요청 → {len(lines)}줄 응답')
    return lines


def _lib_translate(title: str) -> str:
    """대체 경로 1: deep-translator (다른 엔드포인트라 한도가 따로 잡힌다)."""
    try:
        return _translator.translate(title) or ''
    except Exception as e:
        if _is_rate_limited(e):
            raise _RateLimited(str(e))
        raise


def _mymemory_translate(title: str) -> str:
    """대체 경로 2: MyMemory (키 없이 쓰는 무료 API, IP별 일일 글자 한도가 있다)."""
    if sum(c.isascii() and c.isalpha() for c in title) < len(title) * 0.8:
        return ''   # 영문이 아닌 제목은 en|ko 로 넘기면 오히려 망가진다
    r = requests.get('https://api.mymemory.translated.net/get',
                     params={'q': title[:480], 'langpair': 'en|ko'},
                     headers=GTX_HDR, timeout=15)
    if r.status_code == 429:
        raise _RateLimited('HTTP 429')
    if r.status_code != 200:
        return ''
    data = r.json() or {}
    if data.get('quotaFinished'):
        raise _RateLimited('daily quota')
    return (data.get('responseData') or {}).get('translatedText') or ''


def translate_title(title: str) -> str:
    """제목 1건 번역 (배치가 실패한 나머지용). 실패하면 원문 유지."""
    global _trans_streak, _trans_disabled
    if not title or is_korean(title):
        return title
    if _trans_disabled:
        return title

    for attempt in range(TRANSLATE_MAX_RETRY + 1):
        for provider in (_gtx_translate_lines, _lib_translate, _mymemory_translate):
            if _trans_disabled:
                return title
            try:
                _throttle()
                if provider is _gtx_translate_lines:
                    out = provider([title])[0]
                else:
                    out = provider(title)
                if out:
                    _trans_streak = 0
                    return out
            except _RateLimited:
                continue
            except Exception as e:
                print(f"  번역 실패({getattr(provider, '__name__', '')}): {e}", file=sys.stderr)
        _trans_streak += 1
        if _trans_streak >= TRANSLATE_GIVE_UP:
            _trans_disabled = True
            print(f"  번역 중단: 한도 초과가 {_trans_streak}회 이어져 이번 실행은 원문 제목으로 표시",
                  file=sys.stderr)
            return title
        if attempt >= TRANSLATE_MAX_RETRY:
            print(f"  번역 실패(재시도 소진): {title[:50]}", file=sys.stderr)
            return title
        delay = 2 ** (attempt + 1)   # 2 → 4 → 8 → 16초
        print(f"  번역 한도 초과 — {delay}초 후 재시도 ({attempt+1}/{TRANSLATE_MAX_RETRY})", file=sys.stderr)
        time.sleep(delay)
    return title


def _translate_group(titles):
    """제목 묶음 번역: 한 요청으로 시도하고, 안 되면 제목별로 넘어간다."""
    global _trans_streak, _trans_disabled
    for attempt in range(TRANSLATE_MAX_RETRY + 1):
        if _trans_disabled or not titles:
            break
        try:
            _throttle()
            lines = _gtx_translate_lines(titles)
        except _RateLimited:
            lines = None                      # 한도 초과 → 백오프 후 재시도
        except _LineMismatch as e:
            print(f"  번역 배치 줄 수 불일치({e}) — 제목별로 재시도", file=sys.stderr)
            break                             # 다시 보내도 같다 → 제목별 폴백
        except Exception as e:
            print(f"  번역 오류(gtx 배치): {e}", file=sys.stderr)
            break
        if lines:
            _trans_streak = 0
            return dict(zip(titles, lines))
        _trans_streak += 1
        if _trans_streak >= TRANSLATE_GIVE_UP:
            _trans_disabled = True
            print(f"  번역 중단: 한도 초과가 {_trans_streak}회 이어져 이번 실행은 원문 제목으로 표시",
                  file=sys.stderr)
            break
        if attempt >= TRANSLATE_MAX_RETRY:
            break
        delay = 2 ** (attempt + 1)
        print(f"  번역 한도 초과 — {delay}초 후 재시도 ({attempt+1}/{TRANSLATE_MAX_RETRY})", file=sys.stderr)
        time.sleep(delay)

    out = {}
    for t in titles:                          # 폴백: 제목 1건씩
        out[t] = translate_title(t)
    return out


def translate_news(items):
    """화면에 나갈 뉴스만 번역. 여러 제목을 한 요청에 묶어 429를 피한다."""
    pending = [it['titleOrig'] for it in items
               if it.get('titleOrig') and not is_korean(it['titleOrig'])]
    if not pending:
        return items

    groups, cur, size = [], [], 0
    for t in pending:
        if cur and size + len(t) > TRANSLATE_BATCH_CHARS:
            groups.append(cur); cur, size = [], 0
        cur.append(t); size += len(t) + 1
    if cur:
        groups.append(cur)

    ko_by_title = {}
    for g in groups:
        if _trans_disabled:
            break
        ko_by_title.update(_translate_group(g))

    for it in items:
        orig = it.get('titleOrig') or it.get('title') or ''
        it['title'] = ko_by_title.get(orig) or orig
    done = sum(1 for it in items if is_korean(it['title']))
    print(f"  뉴스 번역: {done}/{len(items)}건 한국어", file=sys.stderr)
    return items


def fetch_rss(url, source, n=7):
    items = []
    try:
        feed = feedparser.parse(url)
        # 구글 뉴스 RSS 는 러너 IP 한도로 429(status=429)를 돌려줄 때가 있다.
        # 그대로 두면 뉴스 목록이 CNBC·BBC 몇 건만 남으므로 한 번은 다시 받아 본다.
        if not feed.entries and getattr(feed, 'status', None) in (429, 500, 502, 503):
            print(f"  RSS {source}: HTTP {feed.status} — 2초 후 재시도", file=sys.stderr)
            time.sleep(2)
            feed = feedparser.parse(url)
        for e in feed.entries[:n]:
            title_orig = ' '.join((e.get('title') or '').split())   # 줄바꿈·중복 공백 정리(배치 구분자 보호)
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
            items.append({'id': abs(hash(title_orig)) % 10_000_000,
                          'title': title_orig, 'titleOrig': title_orig,
                          'source': source, 'time': t,
                          'url': e.get('link','#'), **meta})
    except Exception as ex:
        print(f"RSS {source}: {ex}", file=sys.stderr)
    return items


# ── 투자자별 매매동향 ────────────────────────────────────────
# 예전에는 ① KRX(data.krx.co.kr) OTP 파일 다운로드 → ② 네이버 금융 표 크롤링 순으로
# 시도했지만 둘 다 깨져 있었다.
#   ① data.krx.co.kr 는 GitHub Actions 러너(해외 IP)에서 GenerateOTP 가 매번
#      Read timed out — KRX_ID/KRX_PW 계정이 있어도 이 경로는 열리지 않는다.
#   ② 네이버 금융 PC 페이지(sise_market_sum / sise_quant)는 SPA로 개편되어
#      table.type_2 가 사라졌고, 게다가 UTF-8 페이지를 euc-kr 로 강제 디코딩해
#      제목이 '援…' 처럼 깨졌다(한글 종목명도 같이 깨질 수 있었다).
# 그래서 네이버 증권 '투자자별 매매동향' 화면이 실제로 쓰는 JSON API 를 그대로 쓴다.
# 로그인·OTP·KRX 계정이 필요 없고, 응답이 JSON(UTF-8)이라 한글도 깨지지 않는다.
#   GET https://stock.naver.com/api/domestic/market/trend/trendForeignOrg
#       ?investorType=FOREIGNER|ORGANIZATION&tradeType=KRX&marketType=KOSPI|KOSDAQ
#       &startIdx=0&pageSize=20&periodType=DAY
#   → sections.buyRankList / sections.sellRankList
#     accTradeAmount = 순매수(순매도) 금액(원), accTradeVolume = 수량, bizdateTo = 기준일
# 네이버가 제공하는 구분은 외국인·기관 둘뿐이라 연기금·개인은 채우지 않는다.
# (예전에는 거래대금 상위 종목을 연기금·개인 자리에 그대로 복사해 넣어 오해를 샀다.)
NAVER_TREND_URL = 'https://stock.naver.com/api/domestic/market/trend/trendForeignOrg'
INVESTOR_TYPES  = {'외국인': 'FOREIGNER', '기관': 'ORGANIZATION'}
NAVER_HDR = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                   'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'),
    'Accept': 'application/json',
    'Accept-Language': 'ko-KR,ko;q=0.9',
    'Referer': 'https://stock.naver.com/market/stock/kr/trend/foreigner',
}


def _naver_trend(investor_type: str, market: str, page_size: int = 20, timeout: int = 10):
    """네이버 투자자별 매매동향 1건 → sections dict (실패 시 빈 dict)."""
    params = {'investorType': investor_type, 'tradeType': 'KRX', 'marketType': market,
              'startIdx': 0, 'pageSize': page_size, 'periodType': 'DAY'}
    for attempt in range(1, 4):
        try:
            r = requests.get(NAVER_TREND_URL, params=params, headers=NAVER_HDR, timeout=timeout)
            if r.status_code == 200:
                r.encoding = 'utf-8'            # JSON이지만 명시 (한글 깨짐 방지)
                return (r.json() or {}).get('sections') or {}
            print(f"  네이버 수급 {investor_type}/{market}: HTTP {r.status_code}", file=sys.stderr)
            if r.status_code < 500:             # 4xx 는 재시도해도 같다
                return {}
        except Exception as e:
            print(f"  네이버 수급 {investor_type}/{market} 오류({attempt}/3): {e}", file=sys.stderr)
        time.sleep(1.5 * attempt)
    return {}


def _inv_row(row: dict) -> dict:
    """API row → {code, name, amount}. amount 는 순매수/순매도 금액(원, 절댓값)."""
    try:
        amount = abs(int(float(str(row.get('accTradeAmount') or 0))))
    except (TypeError, ValueError):
        amount = 0
    return {'code': str(row.get('itemcode') or '').strip(),
            'name': str(row.get('itemname') or '').strip(),
            'amount': amount}


def fetch_investor_trading():
    """투자자별 순매수/순매도 TOP10 — 네이버 증권 API (KOSPI + KOSDAQ 합산)."""
    data, date = {}, ''
    for label, inv_type in INVESTOR_TYPES.items():
        buy, sell = [], []
        for market in ('KOSPI', 'KOSDAQ'):
            sections = _naver_trend(inv_type, market)
            for row in sections.get('buyRankList') or []:
                date = date or str(row.get('bizdateTo') or '')
                entry = _inv_row(row)
                if entry['amount'] > 0:
                    buy.append(entry)
            for row in sections.get('sellRankList') or []:
                date = date or str(row.get('bizdateTo') or '')
                entry = _inv_row(row)
                if entry['amount'] > 0:
                    sell.append(entry)
        if not (buy or sell):
            print(f"  ✗ {label}: 수급 데이터 없음", file=sys.stderr)
            continue
        buy.sort(key=lambda x: -x['amount'])
        sell.sort(key=lambda x: -x['amount'])
        data[label] = {'buy': buy[:10], 'sell': sell[:10]}
        print(f"  ✓ {label}: 순매수 {len(data[label]['buy'])} · 순매도 {len(data[label]['sell'])}"
              f" (1위 {buy[0]['name']} {buy[0]['amount']:,}원)", file=sys.stderr)

    if not data:
        print("  투자자 거래: 모든 소스 실패", file=sys.stderr)
        return {}
    return {'date': date, 'data': data, 'unit': 'krw',
            'note': '네이버 증권 투자자별 매매동향 (KRX 집계, KOSPI+KOSDAQ)'}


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

    # 화면에 나갈 30건만 번역 (번역 요청 수를 줄이는 가장 확실한 방법)
    top_news = translate_news(uniq[:30])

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
        'news':            top_news,
        'investorTrading': investor,
    }

    os.makedirs(os.path.dirname(os.path.abspath(OUT)), exist_ok=True)
    tmp = OUT + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, OUT)   # 원자적 교체 — 쓰다 만 파일이 남지 않는다
    print(f"Saved {len(quotes)} quotes, {len(crypto)} coins, {len(top_news)} news → {OUT}", file=sys.stderr)


if __name__ == '__main__':
    main()
