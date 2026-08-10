# -*- coding: utf-8 -*-
"""
OPTCG 海贼王卡牌库 · ETL
从 tcgcsv.com (TCGplayer 数据镜像) 拉取 One Piece Card Game (categoryId=68) 全量数据:
  1. groups  -> sets 表 (84 弹)
  2. products -> cards 表 (解析 extendedData, 保留变体)
  3. prices  -> marketPrice
  4. 下载卡图 (400w 详情图 + 200w 网格图) 到 static/
用法: python scripts/etl_build_db.py [--skip-images]
"""
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, 'op.db')
IMG_DIR = os.path.join(ROOT, 'static', 'cards')      # 400w
IMG_SM_DIR = os.path.join(ROOT, 'static', 'cards_sm')  # 200w
BASE = 'https://tcgcsv.com/tcgplayer/68'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}

SKIP_IMAGES = '--skip-images' in sys.argv


def get(url):
    req = urllib.request.Request(url, headers=UA)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError('unreachable')


def get_json(url):
    return json.loads(get(url))


# ============================================================
# 弹名中英映射 + 系列分类
# ============================================================

def series_of(abbr, name):
    """根据弹缩写分类到系列 (英文码 + 中文名)."""
    a = (abbr or '').upper()
    n = (name or '').lower()
    if 'pre-release' in n or 'release event' in n or 'anniversary tournament' in n:
        return 'Event', '活动特典'
    if a.startswith('OP-PR') or a in ('OP-PR',) or a.startswith('OP-DD') or a.startswith('OP-RP') or a.startswith('OP-CS') or a == 'OP-PR':
        return 'Promo', '特典'
    if re.match(r'^OP\d+$', a):
        return 'Booster', '补充包'
    if re.match(r'^EB-\d+$', a) or re.match(r'^PRB-\d+$', a):
        return 'Booster', '补充包'
    if re.match(r'^ST', a) or re.match(r'^LT-\d+$', a) or re.match(r'^SD\d+$', a):
        return 'Starter', '起始卡组'
    return 'Other', '其他'


# 官方简中 / 意译弹名 (缩写 -> 中文)
SET_NAME_CN = {
    'OP01': '浪漫黎明', 'OP02': '巅峰之战', 'OP03': '支柱之威', 'OP04': '群雄割据',
    'OP05': '新时代的觉醒', 'OP06': '双璧之霸者', 'OP07': '五百年后的未来', 'OP08': '两大传说',
    'OP09': '新世界的皇帝', 'OP10': '王者血脉', 'OP11': '神速之拳', 'OP12': '继承的意志',
    'OP13': '承载他的意志', 'OP14': '苍海七武海', 'OP15': '神之岛冒险', 'OP16': '激战之时',
    'OP17': '世界最强战士', 'EB-01': '纪念合集', 'EB-02': '动画25周年合集', 'EB-03': '女主角合集',
    'PRB-01': '精选包 -The Best-', 'PRB-02': '精选包 -The Best- Vol.2',
    'ST-01': '起始卡组：草帽一伙', 'ST-02': '起始卡组：最恶世代', 'ST-03': '起始卡组：王下七武海',
    'ST-04': '起始卡组：动物系能力者军团', 'ST-05': '起始卡组：FILM篇', 'ST-06': '起始卡组：绝对正义',
    'ST-07': '起始卡组：BIG MOM海贼团', 'ST-08': '起始卡组：蒙奇·D·路飞', 'ST-09': '起始卡组：大和',
    'ST-10': '超起始卡组：三大船长', 'ST-11': '起始卡组：乌塔', 'ST-12': '起始卡组：佐罗与山治',
    'ST-13': '超起始卡组：三兄弟', 'ST-14': '起始卡组：3D2Y', 'ST-15': '起始卡组：红发艾德华·纽盖特',
    'ST-16': '起始卡组：乌塔', 'ST-17': '起始卡组：唐吉诃德·多弗朗明哥', 'ST-18': '起始卡组：蒙奇·D·路飞',
    'ST-19': '起始卡组：斯摩格', 'ST-20': '起始卡组：夏洛特·卡塔库栗',
    'ST-21': '起始卡组EX：五档', 'ST-22': '起始卡组：艾斯&纽盖特', 'ST-23': '起始卡组：红发香克斯',
    'ST-24': '起始卡组：波妮', 'ST-25': '起始卡组：巴基', 'ST-26': '起始卡组：蒙奇·D·路飞',
    'ST-27': '起始卡组：马歇尔·D·蒂奇', 'ST-28': '起始卡组：大和', 'ST-29': '起始卡组：蛋头',
    'ST-30': '起始卡组EX：路飞&艾斯', 'ST-31': '起始卡组：蒙奇·D·路飞', 'ST-32': '起始卡组：罗罗诺亚·佐罗',
    'ST-33': '起始卡组：库赞', 'ST-34': '起始卡组：夏洛特·卡塔库栗', 'ST-35': '起始卡组：萨博',
    'ST-36': '起始卡组：尤斯塔斯·基德', 'LT-01': '学习卡组', 'SD01': '起航卡组',
    'OP-PR': '特典卡', 'OP-DD': '试玩卡组', 'OP-RP': '修订包卡', 'OP-CS': '收藏套装',
}


def set_id_of(abbr):
    """缩写 -> 安全 set_id (小写, 去空格)."""
    return re.sub(r'[^a-z0-9]', '', (abbr or '').lower())


# ============================================================
# 卡片字段提取
# ============================================================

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
    """把 TCGplayer product 转成 cards 行. 非卡片返回 None."""
    ed = {x['name']: x['value'] for x in product.get('extendedData', [])}
    if 'CardType' not in ed:
        return None
    ctype = ed['CardType']
    number = ed.get('Number', '')
    # DON!! 卡无编号
    if not number and ctype == 'DON!!':
        number = 'DON'
    if not number:
        return None

    card_name = product.get('cleanName') or product.get('name') or '?'
    # cleanName 形如 "MonkeyDLuffy 024 Parallel" -> 去掉编号和后缀
    base_name = card_name
    m = re.search(r'\s+\d+(?:\s+\(.*\))?$', base_name)
    if m:
        base_name = base_name[:m.start()]
    m2 = re.search(r'\s+\((Parallel|Alternate Art|Manga|Box Topper|Promo|Signed|Winner)\)', base_name, re.I)
    if m2:
        base_name = base_name[:m2.start()]
    base_name = re.sub(r'\s+\(\d+\)$', '', base_name).strip()

    return {
        'card_id': None,  # 后面按编号去重分配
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
        'image_url': product.get('imageUrl', ''),
    }


def dedupe_cards(rows):
    """同 (set, number) 多产品 -> 主版本 + p1/p2 后缀. 返回 (rows, id_suffix_map)."""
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
            # 按优先级排序: 主版本优先, 其次平行/异画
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


# ============================================================
# 主流程
# ============================================================

def main():
    os.makedirs(IMG_DIR, exist_ok=True)
    os.makedirs(IMG_SM_DIR, exist_ok=True)

    print('[1/4] 拉取弹列表 (groups)...')
    groups = get_json(BASE + '/groups')['results']
    print('  共 %d 组' % len(groups))

    set_meta = {}
    for g in groups:
        sid = set_id_of(g['abbreviation'])
        abbr = g['abbreviation'] or sid
        series, series_cn = series_of(abbr, g['name'])
        name_cn = SET_NAME_CN.get(abbr, '') or (re.sub(r'^Starter Deck \d+[EX]*:\s*', '', g['name']))
        released = (g.get('publishedOn') or '')[:10]
        year = int(released[:4]) if len(released) >= 4 else 0
        set_meta[sid] = {
            'set_id': sid,
            'set_name': g['name'],
            'set_name_cn': name_cn,
            'set_series': series,
            'set_series_cn': series_cn,
            'abbreviation': abbr,
            'release_date': released,
            'year': year,
        }

    print('[2/4] 拉取卡牌 (products) + 价格 (prices)...')
    all_cards = []
    price_map = {}

    def fetch_group(sid):
        gid = [g['groupId'] for g in groups if set_id_of(g['abbreviation']) == sid][0]
        try:
            prods = get_json(BASE + '/%d/products' % gid)['results']
            prices = get_json(BASE + '/%d/prices' % gid)['results']
        except Exception as e:
            print('  !! %s 拉取失败: %s' % (sid, e))
            return [], {}
        cards = []
        meta = set_meta[sid]
        for p in prods:
            c = parse_card(p, sid, meta['set_name'], meta['release_date'], meta['year'])
            if c:
                cards.append(c)
        pm = {}
        for pr in prices:
            pm[pr['productId']] = pr
        return cards, pm

    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch_group, sid): sid for sid in set_meta}
        for i, fut in enumerate(as_completed(futs)):
            sid = futs[fut]
            cards, pm = fut.result()
            all_cards.extend(cards)
            price_map.update(pm)
            print('  [%d/%d] %s: %d 张卡' % (i + 1, len(set_meta), sid, len(cards)))

    all_cards = dedupe_cards(all_cards)
    print('  卡片总数 (含变体): %d' % len(all_cards))

    print('[3/4] 建库 op.db ...')
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    db = sqlite3.connect(DB_PATH)
    db.executescript('''
    CREATE TABLE sets (
        set_id        TEXT PRIMARY KEY,
        set_name      TEXT NOT NULL,
        set_name_cn   TEXT DEFAULT '',
        set_series    TEXT NOT NULL,
        set_series_cn TEXT NOT NULL,
        abbreviation  TEXT,
        release_date  TEXT,
        year          INTEGER,
        card_count    INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE cards (
        card_id      TEXT PRIMARY KEY,
        set_id       TEXT NOT NULL,
        set_name     TEXT NOT NULL,
        card_number  TEXT NOT NULL,
        card_name    TEXT NOT NULL,
        card_type    TEXT,
        colors       TEXT,
        cost         TEXT,
        power        TEXT,
        counter      TEXT,
        life         TEXT,
        attributes   TEXT,
        subtypes     TEXT,
        effect       TEXT,
        rarity       TEXT,
        variant      TEXT DEFAULT '',
        image_sm     TEXT,
        image_lg     TEXT,
        tcg_price    TEXT,
        tcg_low      TEXT,
        release_date TEXT,
        year         INTEGER,
        product_id   INTEGER
    );
    CREATE INDEX idx_cards_set ON cards(set_id);
    CREATE INDEX idx_cards_name ON cards(card_name);
    CREATE INDEX idx_cards_type ON cards(card_type);
    CREATE TABLE favorites (
        card_id    TEXT PRIMARY KEY,
        created_at INTEGER NOT NULL DEFAULT (strftime('%s','now'))
    );
    ''')

    # 写入 sets
    card_cnt = {}
    for c in all_cards:
        card_cnt[c['set_id']] = card_cnt.get(c['set_id'], 0) + 1
    for sid, m in set_meta.items():
        m['card_count'] = card_cnt.get(sid, 0)
        db.execute(
            'INSERT INTO sets(set_id,set_name,set_name_cn,set_series,set_series_cn,abbreviation,release_date,year,card_count)'
            ' VALUES(?,?,?,?,?,?,?,?,?)',
            (m['set_id'], m['set_name'], m['set_name_cn'], m['set_series'], m['set_series_cn'],
             m['abbreviation'], m['release_date'], m['year'], m['card_count']))

    # 写入 cards (含价格)
    for c in all_cards:
        pr = price_map.get(c['product_id'], {})
        market = pr.get('marketPrice')
        low = pr.get('lowPrice')
        c['tcg_price'] = str(market) if market is not None else ''
        c['tcg_low'] = str(low) if low is not None else ''
        c['image_lg'] = '/static/cards/%s.jpg' % c['card_id']
        c['image_sm'] = '/static/cards_sm/%s.jpg' % c['card_id']
        db.execute(
            'INSERT INTO cards(card_id,set_id,set_name,card_number,card_name,card_type,colors,cost,power,'
            'counter,life,attributes,subtypes,effect,rarity,variant,image_sm,image_lg,tcg_price,tcg_low,'
            'release_date,year,product_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (c['card_id'], c['set_id'], c['set_name'], c['card_number'], c['card_name'], c['card_type'],
             c['colors'], c['cost'], c['power'], c['counter'], c['life'], c['attributes'], c['subtypes'],
             c['effect'], c['rarity'], c['variant'], c['image_sm'], c['image_lg'], c['tcg_price'],
             c['tcg_low'], c['release_date'], c['year'], c['product_id']))
    db.commit()
    db.close()

    print('[4/4] 下载卡图...')
    if SKIP_IMAGES:
        print('  --skip-images, 跳过')
        return

    def download_pair(cid, url):
        if not url:
            return cid, None
        lg = os.path.join(IMG_DIR, cid + '.jpg')
        sm = os.path.join(IMG_SM_DIR, cid + '.jpg')
        if os.path.exists(lg) and os.path.exists(sm):
            return cid, 'cached'
        try:
            req = urllib.request.Request(url.replace('_200w.jpg', '_400w.jpg'), headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                lg_data = r.read()
            req2 = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req2, timeout=30) as r:
                sm_data = r.read()
            with open(lg, 'wb') as f:
                f.write(lg_data)
            with open(sm, 'wb') as f:
                f.write(sm_data)
            return cid, len(lg_data)
        except Exception as e:
            return cid, 'FAIL %s' % e

    jobs = [(c['card_id'], c['image_url']) for c in all_cards if c['image_url']]
    ok = fail = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = {ex.submit(download_pair, cid, url): cid for cid, url in jobs}
        for i, fut in enumerate(as_completed(futs)):
            cid, res = fut.result()
            if isinstance(res, int):
                ok += 1
            elif res == 'cached':
                pass
            else:
                fail += 1
                if fail <= 10:
                    print('  !! %s: %s' % (cid, res))
            if (i + 1) % 500 == 0:
                print('  ... %d/%d 张图 (%.0fs)' % (i + 1, len(jobs), time.time() - t0))
    print('  图片完成: 下载 %d, 失败 %d, 总计 %d (%.0fs)' % (ok, fail, len(jobs), time.time() - t0))


if __name__ == '__main__':
    main()
