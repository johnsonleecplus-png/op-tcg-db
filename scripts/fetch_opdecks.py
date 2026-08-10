# -*- coding: utf-8 -*-
"""
从 onepiecetopdecks.com 批量补卡图 (缺图 238 + 占位 23 = 261 张)
策略: GET /cards/{card_number小写} 页面 -> 提取 uploads 图片 -> 按卡号匹配原图
(文件名 = {CARD_NUMBER大写}.jpg, 无 -WxH 尺寸后缀) -> 下载 -> PIL 转 JPEG 生成大小图。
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
SITE = 'https://onepiecetopdecks.com'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
REFERER = SITE + '/'
proxy = urllib.request.ProxyHandler({'https': 'http://127.0.0.1:7890', 'http': 'http://127.0.0.1:7890'})
OPENER = urllib.request.build_opener(proxy)
OPENER.addheaders = [('User-Agent', UA), ('Referer', REFERER)]

PLACEHOLDER_BYTES = {10523, 35917}


def is_placeholder(path):
    if not os.path.exists(path):
        return True
    try:
        if os.path.getsize(path) in PLACEHOLDER_BYTES:
            return True
        with Image.open(path) as im:
            return im.mode == 'L'
    except Exception:
        return False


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


def page_images(html):
    """返回页面所有 uploads 图片文件名(去重, 去 siteground/icon 资源)"""
    out = set()
    for m in re.finditer(r'https://onepiecetopdecks\.com/wp-content/uploads/[^"\s)+?]+', html):
        u = m.group(0).rstrip(')')
        if 'siteground' in u or 'cropped' in u or 'favicon' in u:
            continue
        fn = u.rsplit('/', 1)[-1]
        if fn.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
            out.add((u, fn))
    return out


def find_card_img(html, num):
    """num 大写形式 (如 ST01-005 / DON). 返回原图 URL 或 None"""
    num = num.upper().strip()
    base = num  # 精确文件名(去扩展名)匹配
    for u, fn in page_images(html):
        fn_base = re.sub(r'-\d+x\d+(?=\.)', '', fn).rsplit('.', 1)[0].upper()
        # 精确: ST01-005.jpg
        if fn_base == base:
            return u
    # 宽松: 文件名以 num 开头
    for u, fn in page_images(html):
        fn_base = re.sub(r'-\d+x\d+(?=\.)', '', fn).rsplit('.', 1)[0].upper()
        if fn_base.startswith(base + '-') or fn_base.startswith(base + '_'):
            return u
    return None


def process(card_id, card_number):
    if not card_number:
        return card_id, 'NO_NUMBER'
    page_url = SITE + '/cards/' + card_number.lower()
    try:
        html = fetch(page_url).decode('utf-8', 'ignore')
    except Exception as e:
        return card_id, 'PAGE %s' % type(e).__name__
    img_url = find_card_img(html, card_number)
    if not img_url:
        return card_id, 'NO_MATCH'
    try:
        data = fetch(img_url)
    except Exception as e:
        return card_id, 'DL %s' % type(e).__name__
    try:
        im = Image.open(BytesIO(data))
        if im.mode != 'RGB':
            im = im.convert('RGB')
        if im.width < 150:
            return card_id, 'TOO_SMALL %dx%d' % im.size
        # 大图
        lg = os.path.join(IMG_DIR, card_id + '.jpg')
        im.save(lg, 'JPEG', quality=92)
        # 小图 200w
        w = 200
        h = int(im.height * w / im.width)
        sm = im.resize((w, h), Image.LANCZOS)
        sm_path = os.path.join(IMG_SM_DIR, card_id + '.jpg')
        sm.save(sm_path, 'JPEG', quality=88)
        return card_id, 'OK %dx%d %dB' % (im.width, im.height, len(data))
    except Exception as e:
        return card_id, 'PIL %s' % e


def main():
    db = sqlite3.connect(DB_PATH)
    rows = db.execute('SELECT card_id, card_number FROM cards').fetchall()
    missing = []
    for card_id, card_number in rows:
        lg = os.path.join(IMG_DIR, card_id + '.jpg')
        sm = os.path.join(IMG_SM_DIR, card_id + '.jpg')
        if is_placeholder(lg) or is_placeholder(sm):
            missing.append((card_id, card_number))
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == 'fails':
        # 从上次失败清单恢复, 只重跑这些卡
        fails_path = os.path.join(ROOT, 'scripts', '_opdecks_fails.txt')
        if os.path.exists(fails_path):
            fail_ids = set(l.split('\t')[0] for l in open(fails_path, encoding='utf-8'))
            missing = [(cid, num) for cid, num in missing if cid in fail_ids]
            print('从失败清单恢复: %d 张' % len(missing))
    elif len(sys.argv) > 1:
        missing = missing[:int(sys.argv[1])]
    print('待补 %d 张' % len(missing))

    ok = fail = 0
    fails = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(process, cid, num): cid for cid, num in missing}
        for i, fut in enumerate(as_completed(futs)):
            cid, res = fut.result()
            if res.startswith('OK'):
                ok += 1
            else:
                fail += 1
                fails.append((cid, res))
                if fail <= 30:
                    print('  !! %s: %s' % (cid, res))
            if (i + 1) % 50 == 0:
                print('  ... %d/%d (%.0fs) ok=%d fail=%d' % (i + 1, len(missing), time.time() - t0, ok, fail))
    print('完成: 成功 %d, 失败 %d, 用时 %.0fs' % (ok, fail, time.time() - t0))
    if fails:
        with open(os.path.join(ROOT, 'scripts', '_opdecks_fails.txt'), 'w', encoding='utf-8') as f:
            f.write('\n'.join('%s\t%s' % (cid, msg) for cid, msg in fails))
        print('失败明细已写入 scripts/_opdecks_fails.txt (%d 条)' % len(fails))


if __name__ == '__main__':
    main()
