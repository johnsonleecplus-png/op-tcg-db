# -*- coding: utf-8 -*-
"""
OPCG 卡图补漏脚本
从 op.db 找出本地缺图的卡, 按 set 重新拉 tcgcsv products 匹配 product_id,
拿到 imageUrl 后下载 (400w 大图 + 200w 小图), 带 Referer 防盗链头, 失败重试。
用法: python scripts/backfill_images.py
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
IMG_DIR = os.path.join(ROOT, 'static', 'cards')       # 400w
IMG_SM_DIR = os.path.join(ROOT, 'static', 'cards_sm')  # 200w
BASE = 'https://tcgcsv.com/tcgplayer/68'

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
REFERER = 'https://www.tcgplayer.com/'

# TCGplayer 对未发售/无图产品会返回 400x229 灰度 "Coming Soon" 占位图。
# 这些文件存在但内容是占位图, 必须视为缺图重下。
PLACEHOLDER_BYTES = {10523, 35917}


def is_placeholder(path):
    """文件是占位图(灰度 Coming Soon) 或大小符合占位特征 -> True"""
    if not os.path.exists(path):
        return True
    try:
        if os.path.getsize(path) in PLACEHOLDER_BYTES:
            return True
        from PIL import Image
        with Image.open(path) as im:
            return im.mode == 'L'
    except Exception:
        return False


def get_bytes(url, referer=True, tries=3):
    headers = {'User-Agent': UA}
    if referer:
        headers['Referer'] = REFERER
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:
            if attempt == tries - 1:
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError('unreachable')


def get_json(url):
    return json.loads(get_bytes(url, referer=False))


def main():
    db = sqlite3.connect(DB_PATH)
    # 所有卡 + 本地文件是否存在
    rows = db.execute('SELECT card_id, set_id, product_id FROM cards').fetchall()
    missing = []
    for card_id, set_id, pid in rows:
        lg = os.path.join(IMG_DIR, card_id + '.jpg')
        sm = os.path.join(IMG_SM_DIR, card_id + '.jpg')
        if is_placeholder(lg) or is_placeholder(sm):
            missing.append((card_id, set_id, pid))
    print('本地缺图/占位: %d 张' % len(missing))

    if not missing:
        print('全部齐全, 无事可做')
        return

    # 按 set 分组
    by_set = {}
    for card_id, set_id, pid in missing:
        by_set.setdefault(set_id, []).append((card_id, pid))
    print('涉及弹: %d' % len(by_set))

    # 拉 groups 拿 groupId
    groups = get_json(BASE + '/groups')['results']
    gid_of = {}
    for g in groups:
        sid = re.sub(r'[^a-z0-9]', '', (g.get('abbreviation') or '').lower())
        gid_of[sid] = g['groupId']

    # set_id -> productId -> imageUrl
    url_map = {}

    def fetch_set(sid):
        gid = gid_of.get(sid)
        if not gid:
            return sid, 'NO_GROUP'
        try:
            prods = get_json(BASE + '/%d/products' % gid)['results']
            return sid, {p['productId']: p.get('imageUrl', '') for p in prods}
        except Exception as e:
            return sid, 'FAIL %s' % e

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(fetch_set, sid): sid for sid in by_set}
        for fut in as_completed(futs):
            sid, res = fut.result()
            if isinstance(res, dict):
                url_map.update({(sid, pid): u for pid, u in res.items() if u})
            else:
                print('  !! %s: %s' % (sid, res))

    # 收集下载任务
    jobs = []
    no_url = 0
    for sid, items in by_set.items():
        for card_id, pid in items:
            u = url_map.get((sid, pid))
            if u:
                jobs.append((card_id, u))
            else:
                no_url += 1
    print('可下载 %d, 无 URL %d' % (len(jobs), no_url))

    def download_pair(item):
        cid, url = item
        lg = os.path.join(IMG_DIR, cid + '.jpg')
        sm = os.path.join(IMG_SM_DIR, cid + '.jpg')
        if not is_placeholder(lg) and not is_placeholder(sm):
            return cid, 'cached'
        try:
            lg_data = get_bytes(url.replace('_200w.jpg', '_400w.jpg'))
            sm_data = get_bytes(url)
            with open(lg, 'wb') as f:
                f.write(lg_data)
            with open(sm, 'wb') as f:
                f.write(sm_data)
            return cid, len(lg_data)
        except Exception as e:
            return cid, 'FAIL %s' % e

    ok = fail = 0
    fails = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = {ex.submit(download_pair, j): j[0] for j in jobs}
        for i, fut in enumerate(as_completed(futs)):
            cid, res = fut.result()
            if isinstance(res, int):
                ok += 1
            elif res == 'cached':
                pass
            else:
                fail += 1
                fails.append((cid, res))
                if fail <= 20:
                    print('  !! %s: %s' % (cid, res))
            if (i + 1) % 200 == 0:
                print('  ... %d/%d (%.0fs)' % (i + 1, len(jobs), time.time() - t0))
    print('补图完成: 成功 %d, 失败 %d, 用时 %.0fs' % (ok, fail, time.time() - t0))
    if fails:
        with open(os.path.join(ROOT, 'scripts', '_backfill_fails.txt'), 'w', encoding='utf-8') as f:
            f.write('\n'.join('%s\t%s' % (cid, msg) for cid, msg in fails))
        print('失败明细已写入 scripts/_backfill_fails.txt (%d 条)' % len(fails))


if __name__ == '__main__':
    main()
