# -*- coding: utf-8 -*-
"""
从官方日站 onepiece-cardgame.com 批量补卡图 (剩余 121 张)
URL 模式: https://onepiece-cardgame.com/images/cardlist/card/{编号}.png
变体卡: 编号_p1/_p2...  (card_id 带 -pN 后缀)
注意: 日站图为日文版, TCGplayer 放开后可重跑 backfill 换英文图。
"""
import os
import re
import sqlite3
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, 'op.db')
IMG_DIR = os.path.join(ROOT, 'static', 'cards')
IMG_SM_DIR = os.path.join(ROOT, 'static', 'cards_sm')
BASE = 'https://onepiece-cardgame.com/images/cardlist/card/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
proxy = urllib.request.ProxyHandler({'https': 'http://127.0.0.1:7890', 'http': 'http://127.0.0.1:7890'})
OPENER = urllib.request.build_opener(proxy)
OPENER.addheaders = [('User-Agent', UA)]


def fetch(url, tries=3):
    last = None
    for attempt in range(tries):
        try:
            with OPENER.open(url, timeout=30) as r:
                return r.read()
        except Exception as e:
            last = e
            time.sleep(1.0 * (attempt + 1))
    raise last


def jp_candidates(card_id, card_number):
    """返回候选文件名列表(优先变体)"""
    num = card_number.upper().strip()
    m = re.search(r'-p(\d+)$', card_id)
    if m and not num.endswith('P') and '-P' not in num:
        return ['%s_p%s' % (num, m.group(1)), num]
    return [num]


def process(card_id, card_number):
    for fn in jp_candidates(card_id, card_number):
        u = BASE + fn + '.png'
        try:
            data = fetch(u)
        except Exception:
            continue
        try:
            im = Image.open(BytesIO(data))
            if im.mode != 'RGB':
                im = im.convert('RGB')
            if im.width < 150:
                return card_id, 'SMALL %dx%d %s' % (im.width, im.height, fn)
            lg = os.path.join(IMG_DIR, card_id + '.jpg')
            im.save(lg, 'JPEG', quality=92)
            w = 200
            h = int(im.height * w / im.width)
            sm = im.resize((w, h), Image.LANCZOS)
            sm.save(os.path.join(IMG_SM_DIR, card_id + '.jpg'), 'JPEG', quality=88)
            return card_id, 'OK %s %dx%d' % (fn, im.width, im.height)
        except Exception as e:
            return card_id, 'PIL %s' % e
    return card_id, 'NOT_FOUND'


def main():
    fails_path = os.path.join(ROOT, 'scripts', '_opdecks_fails.txt')
    fail_ids = set(l.split('\t')[0] for l in open(fails_path, encoding='utf-8'))
    db = sqlite3.connect(DB_PATH)
    rows = db.execute(
        'SELECT card_id, card_number FROM cards WHERE card_id IN (%s)'
        % ','.join('?' * len(fail_ids)), list(fail_ids)).fetchall()
    print('待补 %d 张' % len(rows))

    ok = fail = 0
    fails = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(process, cid, num): cid for cid, num in rows}
        for i, fut in enumerate(as_completed(futs)):
            cid, res = fut.result()
            if res.startswith('OK'):
                ok += 1
            else:
                fail += 1
                fails.append((cid, res))
                if fail <= 25:
                    print('  !! %s: %s' % (cid, res))
            if (i + 1) % 40 == 0:
                print('  ... %d/%d (%.0fs) ok=%d fail=%d' % (i + 1, len(rows), time.time() - t0, ok, fail))
    print('完成: 成功 %d, 失败 %d, 用时 %.0fs' % (ok, fail, time.time() - t0))
    if fails:
        out = os.path.join(ROOT, 'scripts', '_jp_fails.txt')
        with open(out, 'w', encoding='utf-8') as f:
            f.write('\n'.join('%s\t%s' % (cid, msg) for cid, msg in fails))
        print('失败明细: %s (%d)' % (out, len(fails)))


if __name__ == '__main__':
    main()
