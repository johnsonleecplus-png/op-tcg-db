#!/usr/bin/env python3
"""增量拉取新弹卡数据 (TCGCSV → op.db)。

用法:
    python fetch_new_sets.py op17re sd01 [更多 set_id...]

- 从 tcgcsv.com/tcgplayer/68 拉取指定弹 (group) 的 products + prices
- 复用 ETL 的字段解析 / 变体去重逻辑 (card_id 生成与 etl_build_db.py 完全一致)
- UPSERT 入库: 已存在的卡更新, 新卡插入; 不动 favorites / 其他弹
- 不下载图片 (图片交给 backfill_images.py, 或发行后跑 fetch_jp_cards.py)

Proxy: 默认走 http://127.0.0.1:7890 (用户网络环境), 失败退回直连。
"""
import sys
import os
import re
import json
import sqlite3
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, 'op.db')
BASE = 'https://tcgcsv.com/tcgplayer/68'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'}

# ---- 网络 (代理优先, 直连兜底) ----
def _opener():
    try:
        proxy = urllib.request.ProxyHandler({'https': 'http://127.0.0.1:7890', 'http': 'http://127.0.0.1:7890'})
        op = urllib.request.build_opener(proxy)
        op.addheaders = list(UA.items())
        return op
    except Exception:
        return None

OPENER = _opener()

def get(url, timeout=30):
    last = None
    for attempt in range(3):
        try:
            with OPENER.open(url, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
            if attempt == 2:
                break
    # 直连兜底
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:
        raise RuntimeError(f'fetch failed {url}: {last} / {e}')

def get_json(url):
    return json.loads(get(url))

# ---- 字段解析 (与 etl_build_db.py 保持一致) ----
VARIANT_PATTERNS = [
    (r'\(Parallel\)', '平行版'),
    (r'\(Alternate Art\)|\(Manga\)|\(Alt\.? Art\)', '异画版'),
    (r'\(Box Topper\)', '盒顶卡'),
    (r'\(Promo\)|\(PR\)|Film RED Promo', '特典'),
    (r'\(Signed\)', '签名版'),
    (r'\(Winner\)', '冠军版'),
]

def parse_variant(name):
    for pat, zh in VARIANT_PATTERNS:
        if re.search(pat, name, re.IGNORECASE):
            return zh
    return ''

def parse_card(product, set_id, set_name, release_date, year):
    ed = {x['name']: x['value'] for x in product.get('extendedData', [])}
    if 'CardType' not in ed:
        return None
    ctype = ed['CardType']
    number = ed.get('Number', '')
    if not number and ctype == 'DON!!':
        number = 'DON'
    if not number:
        return None
    card_name = product.get('cleanName') or product.get('name') or '?'
    base_name = card_name
    m = re.search(r'\s+\d+(?:\s+\(.*\))?$', base_name)
    if m:
        base_name = base_name[:m.start()]
    m2 = re.search(r'\s+\((Parallel|Alternate Art|Manga|Box Topper|Promo|Signed|Winner)\)', base_name, re.I)
    if m2:
        base_name = base_name[:m2.start()]
    base_name = re.sub(r'\s+\(\d+\)$', '', base_name).strip()
    return {
        'card_id': None,
        'set_id': set_id,
        'set_name': set_name,
        'card_number': number,
        'card_name': base_name,
        'card_type': ctype,
        'colors': ed.get('Color', ''),
        'cost': ed.get('Cost', ''),
        'power': ed.get('Power', ''),
        'counter': ed.get('Counterplus', ''),
        'life': ed.get('Life', ''),
        'attributes': ed.get('Attribute', ''),
        'subtypes': ed.get('Subtypes', ''),
        'effect': ed.get('Description', ''),
        'rarity': ed.get('Rarity', ''),
        'variant': parse_variant(product.get('name', '')),
        'release_date': release_date,
        'year': year,
        'product_id': product.get('productId'),
    }

def dedupe_cards(rows):
    """同 (set, number) 多产品 -> 主版本 + p1/p2 后缀 (与 ETL 一致)."""
    by_num = {}
    for r in rows:
        by_num.setdefault(r['card_number'], []).append(r)
    out = []
    for num, group in by_num.items():
        if len(group) == 1:
            r = group[0]
            r['card_id'] = '%s-%s' % (r['set_id'], num.lower())
            out.append(r)
        else:
            def prio(r):
                v = r['variant']
                if not v:
                    return 0
                if v == '平行版':
                    return 1
                if v == '异画版':
                    return 2
                return 3
            group.sort(key=prio)
            for i, r in enumerate(group):
                if i == 0:
                    r['card_id'] = '%s-%s' % (r['set_id'], num.lower())
                else:
                    r['card_id'] = '%s-%s-p%d' % (r['set_id'], num.lower(), i)
                out.append(r)
    return out

# ---- 入库 (UPSERT, 不丢 favorites) ----
def upsert(rows, price_map):
    db = sqlite3.connect(DB_PATH)
    cur = db.cursor()
    sql = '''
        INSERT INTO cards(card_id,set_id,set_name,card_number,card_name,card_type,colors,cost,power,
            counter,life,attributes,subtypes,effect,rarity,variant,image_sm,image_lg,tcg_price,tcg_low,
            release_date,year,product_id)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(card_id) DO UPDATE SET
            set_name=excluded.set_name, card_number=excluded.card_number, card_name=excluded.card_name,
            card_type=excluded.card_type, colors=excluded.colors, cost=excluded.cost, power=excluded.power,
            counter=excluded.counter, life=excluded.life, attributes=excluded.attributes,
            subtypes=excluded.subtypes, effect=excluded.effect, rarity=excluded.rarity,
            variant=excluded.variant, tcg_price=excluded.tcg_price, tcg_low=excluded.tcg_low,
            release_date=excluded.release_date, year=excluded.year, product_id=excluded.product_id
    '''
    n_new = 0
    n_upd = 0
    for c in rows:
        pr = price_map.get(c['product_id'], {})
        market = pr.get('marketPrice')
        low = pr.get('lowPrice')
        tcg_price = str(market) if market is not None else ''
        tcg_low = str(low) if low is not None else ''
        c['tcg_price'] = tcg_price
        c['tcg_low'] = tcg_low
        c['image_lg'] = '/static/cards/%s.jpg' % c['card_id']
        c['image_sm'] = '/static/cards_sm/%s.jpg' % c['card_id']
        existed = cur.execute('SELECT 1 FROM cards WHERE card_id=?', (c['card_id'],)).fetchone()
        cur.execute(sql, (c['card_id'], c['set_id'], c['set_name'], c['card_number'], c['card_name'],
                          c['card_type'], c['colors'], c['cost'], c['power'], c['counter'], c['life'],
                          c['attributes'], c['subtypes'], c['effect'], c['rarity'], c['variant'],
                          c['image_sm'], c['image_lg'], c['tcg_price'], c['tcg_low'],
                          c['release_date'], c['year'], c['product_id']))
        if existed:
            n_upd += 1
        else:
            n_new += 1
    # 更新 sets.card_count
    for sid in set(r['set_id'] for r in rows):
        cnt = cur.execute('SELECT COUNT(*) FROM cards WHERE set_id=?', (sid,)).fetchone()[0]
        cur.execute('UPDATE sets SET card_count=? WHERE set_id=?', (cnt, sid))
    db.commit()
    db.close()
    return n_new, n_upd

def main():
    targets = [a.lower() for a in sys.argv[1:]]
    if not targets:
        print('usage: python fetch_new_sets.py <set_id> [more...]')
        sys.exit(1)

    groups = get_json(BASE + '/groups')['results']
    gmap = {}
    for g in groups:
        sid = re.sub(r'[^a-z0-9]', '', (g.get('abbreviation') or '').lower())
        gmap[sid] = g

    for sid in targets:
        g = gmap.get(sid)
        if not g:
            print(f'!! {sid}: TCGCSV 无此弹 (abbr={sid})')
            continue
        gid = g['groupId']
        prods = get_json(f'{BASE}/{gid}/products')['results']
        print(f'== {sid} ({g["name"]}) groupId={gid} products={len(prods)}')
        if not prods:
            print(f'   {sid}: 源上还没有卡数据 (未发售/未收录), 跳过')
            continue
        prices = get_json(f'{BASE}/{gid}/prices')['results']
        released = (g.get('publishedOn') or '')[:10]
        year = int(released[:4]) if len(released) >= 4 else 0
        rows = []
        for p in prods:
            c = parse_card(p, sid, g['name'], released, year)
            if c:
                rows.append(c)
        rows = dedupe_cards(rows)
        pm = {pr['productId']: pr for pr in prices}
        n_new, n_upd = upsert(rows, pm)
        print(f'   {sid}: 入库 {len(rows)} 张 (新增 {n_new} / 更新 {n_upd})')
        print(f'   下一步: python backfill_images.py 拉图 (或等图源开放后重跑)')

if __name__ == '__main__':
    main()
