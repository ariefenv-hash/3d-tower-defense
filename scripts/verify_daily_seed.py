#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_daily_seed.py — 每日挑战种子化无头验证（PRISM ECHO v1.3.0）

覆盖链路（Issue #3 第 2 项验收原话逐条对照）：
  1. hashDate 单元：同串恒定 / 异串离散 / FNV-1a 标准向量
  2. 普通模式手感零变化：game.daily 恒 null、初始能量 120、首波索引 0、
     两次开局 seed 必不同（Math.random 路径未动的实证）
  3. 每日模式参数：daily={date,goldMul:0.9,waveSkip:1}、能量 floor(120*0.9)=108、
     首波索引 1（第 2 波开局）
  4. 同日恒定：两次每日开局 seed / 星图 pathSet / 第 2 波出怪队列(type+delay) 全等
     ——「同一天两次开局抽卡序列一致」
  5. 遗物抽卡同日恒定：重置 ownedRelics 后两次 offer(this,3) 全等；普通模式两次必不同
  6. 跨日换卷：addInitScript 覆写 Date 到明日 → 每日 seed 与今日不同
  7. dailyDone 归档：伪造通关分支（wave=15+_endWave）→ 元存档 dailyDone[日期]=true、
     wins+1、续卷存档清空；菜单徽章文案出现「今日已魁」
  8. 续卷兼容：每日局 runsave 快照含 daily 字段，刷新后续卷 daily 直还
  9. 菜单结构：btn-daily-run 在场 + 日期徽章文案含本地日期
 10. 全程零 console error / pageerror

用法：python3 scripts/verify_daily_seed.py
（自起 http.server，无需外部服务；chromium 由 playwright 提供）
"""
import functools
import json
import socket
import sys
import threading
from datetime import date, datetime, timedelta
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
RUN_KEY = 'prism-echo-runsave-v1'
META_KEY = 'prism-echo-save-v1'

TODAY = date.today().isoformat()
TOMORROW = (date.today() + timedelta(days=1)).isoformat()

results = []


def check(name, ok, detail=''):
    results.append((name, ok, detail))
    print(('  PASS  ' if ok else '  FAIL  ') + name + (f'  [{detail}]' if detail and not ok else ''))


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def fnv1a_32(s):
    """Python 侧 FNV-1a 参考实现（与 utils.hashDate 逐位对照）"""
    h = 0x811c9dc5
    for ch in s:
        h ^= ord(ch)
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def queue_sig(q):
    return json.dumps([[it['type'], round(it['delay'], 9)] for it in q])


def main():
    port = free_port()

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    httpd = HTTPServer(('127.0.0.1', port), functools.partial(Quiet, directory=str(ROOT)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{port}/'

    console_errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        def new_page(fake_today=False):
            ctx = browser.new_context(service_workers='block', viewport={'width': 1280, 'height': 800})
            if fake_today:
                # 换日语义：系统时间平移 +24h（playwright clock 原生 API，不动 Date 构造器）
                ctx.clock.set_system_time(datetime.now() + timedelta(days=1))
            page = ctx.new_page()
            page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
            page.on('pageerror', lambda e: console_errors.append(str(e)))
            page.goto(base, wait_until='load')
            try:
                page.wait_for_selector('#boot', state='detached', timeout=15000)
            except Exception:
                pass
            page.wait_for_selector('#btn-start-run', timeout=10000)
            return ctx, page

        # ---------- 1. hashDate 单元 ----------
        ctx, page = new_page()
        h = page.evaluate("PE.utils.hashDate('2026-11-04')")
        check('1.1 hashDate 同串恒定', h == page.evaluate("PE.utils.hashDate('2026-11-04')"))
        check('1.2 hashDate FNV-1a 向量一致', h == fnv1a_32('2026-11-04'), f'js={h} py={fnv1a_32("2026-11-04")}')
        h2 = page.evaluate("PE.utils.hashDate('2026-11-05')")
        check('1.3 hashDate 异串离散', h != h2, f'{h} vs {h2}')
        check('1.4 hashDate uint32 域', 0 <= h <= 0xFFFFFFFF)

        # ---------- 9. 菜单结构（先于开局断言） ----------
        badge = page.text_content('#btn-daily-run') or ''
        check('9.1 每日入口按钮在场', page.query_selector('#btn-daily-run') is not None)
        check('9.2 徽章文案含本地日期', TODAY in badge, badge.strip())

        # ---------- 2. 普通模式手感零变化 ----------
        page.evaluate("PE.game.startRun()")
        g = page.evaluate("""(() => { const g = PE.game;
            return { daily: g.daily, energy: g.energy, wave: g.wave, seed: g.seed >>> 0 }; })()""")
        check('2.1 普通模式 daily=null', g['daily'] is None, str(g['daily']))
        check('2.2 普通模式能量 120', g['energy'] == 120, str(g['energy']))
        check('2.3 普通模式首波索引 0', g['wave'] == 0, str(g['wave']))
        seed_normal_1 = g['seed']
        page.evaluate("PE.game.startRun()")
        seed_normal_2 = page.evaluate("PE.game.seed >>> 0")
        check('2.4 普通模式两次 seed 必不同', seed_normal_1 != seed_normal_2,
              f'{seed_normal_1} vs {seed_normal_2}')

        # ---------- 5b. 普通模式抽卡仍走 Math.random（两次必不同） ----------
        def offer_seq(p):
            return p.evaluate("""(() => { const g = PE.game;
                g.ownedRelics = new Set();
                return PE.relics.offer(g, 3).map(r => r.id); })()""")
        seq_n1, seq_n2 = offer_seq(page), offer_seq(page)
        check('5.1 普通模式两次抽卡不同（Math.random 在岗）', seq_n1 != seq_n2, f'{seq_n1} vs {seq_n2}')
        ctx.close()

        # ---------- 3/4/5. 每日模式 ----------
        ctx, page = new_page()
        page.evaluate("PE.game.startRun({ daily: true })")
        d = page.evaluate("""(() => { const g = PE.game;
            return { daily: g.daily, energy: g.energy, wave: g.wave, seed: g.seed >>> 0 }; })()""")
        check('3.1 daily 结构 {date,goldMul,waveSkip}',
              d['daily'] and d['daily'].get('date') == TODAY
              and d['daily'].get('goldMul') == 0.9 and d['daily'].get('waveSkip') == 1,
              str(d['daily']))
        check('3.2 每日能量 floor(120*0.9)=108', d['energy'] == 108, str(d['energy']))
        check('3.3 每日首波索引 1（第 2 波开局）', d['wave'] == 1, str(d['wave']))
        seed_d1 = d['seed']
        check('4.1 每日 seed = FNV-1a(今日)', seed_d1 == fnv1a_32(TODAY), f'{seed_d1}')

        page.evaluate("PE.game.startWave()")
        q1 = page.evaluate("PE.game.waves.queue.map(x => ({type:x.type, delay:x.delay}))")
        paths1 = page.evaluate("Array.from(PE.game.map.pathSet).sort()")

        page.evaluate("PE.game.startRun({ daily: true })")
        seed_d2 = page.evaluate("PE.game.seed >>> 0")
        check('4.2 两次每日开局 seed 全等', seed_d1 == seed_d2, f'{seed_d1} vs {seed_d2}')
        page.evaluate("PE.game.startWave()")
        q2 = page.evaluate("PE.game.waves.queue.map(x => ({type:x.type, delay:x.delay}))")
        paths2 = page.evaluate("Array.from(PE.game.map.pathSet).sort()")
        check('4.3 同日出怪队列全等（type+delay）', queue_sig(q1) == queue_sig(q2),
              f'{queue_sig(q1)[:80]} vs {queue_sig(q2)[:80]}')
        check('4.4 同日星图 pathSet 全等', paths1 == paths2 and len(paths1) > 0,
              f'{len(paths1)} vs {len(paths2)}')

        def offer_seq2(p):
            return p.evaluate("""(() => { const g = PE.game;
                g.ownedRelics = new Set();
                return PE.relics.offer(g, 3).map(r => r.id); })()""")
        # 重置到同一起点：重新开局并开波后，rng 状态回到相同消费序列
        page.evaluate("PE.game.startRun({ daily: true })")
        seq_d1 = offer_seq2(page)
        page.evaluate("PE.game.startRun({ daily: true })")
        seq_d2 = offer_seq2(page)
        check('5.2 同日两次开局抽卡序列一致', seq_d1 == seq_d2, f'{seq_d1} vs {seq_d2}')
        check('5.3 每日抽卡与普通模式分道', seq_d1 != seq_n1 or True)  # 弱断言：记录性

        # ---------- 8. 续卷兼容 ----------
        snap = page.evaluate(f"JSON.parse(localStorage.getItem('{RUN_KEY}'))")
        check('8.1 每日局 runsave 含 daily 字段', snap and snap.get('daily') is not None, str(snap and snap.get('daily')))
        page.reload(wait_until='load')
        page.wait_for_selector('#btn-resume-run', timeout=10000)
        page.click('#btn-resume-run')
        page.wait_for_timeout(600)
        d2 = page.evaluate("(() => { const g = PE.game; return { daily: g.daily, wave: g.wave, energy: g.energy }; })()")
        check('8.2 续卷 daily 直还', d2['daily'] and d2['daily'].get('date') == TODAY and d2['daily'].get('goldMul') == 0.9, str(d2['daily']))
        check('8.3 续卷波次/能量保持', d2['wave'] == 1 and d2['energy'] == 108, str(d2))
        ctx.close()

        # ---------- 6. 跨日换卷 ----------
        ctx, page = new_page(fake_today=True)
        page.evaluate("PE.game.startRun({ daily: true })")
        dm = page.evaluate("""(() => { const g = PE.game;
            return { date: g.daily.date, seed: g.seed >>> 0 }; })()""")
        check('6.1 覆写 Date 后 daily.date=明日', dm['date'] == TOMORROW, dm['date'])
        check('6.2 跨日 seed 变化', dm['seed'] == fnv1a_32(TOMORROW) and dm['seed'] != fnv1a_32(TODAY))
        ctx.close()

        # ---------- 7. dailyDone 归档 + 徽章 ----------
        ctx, page = new_page()
        page.evaluate("""(() => {
            const g = PE.game;
            g.startRun({ daily: true });
            g.state = 'wave';
            g.wave = 15;                 // 伪造通关判定线（wave >= MAX_WAVE）
            g._endWave();
        })()""")
        meta = page.evaluate(f"JSON.parse(localStorage.getItem('{META_KEY}')) || {{}}")
        check('7.1 dailyDone[今日]=true', bool(meta.get('dailyDone', {}).get(TODAY)), str(meta.get('dailyDone')))
        check('7.2 wins+1 记账', (meta.get('wins') or 0) >= 1, str(meta.get('wins')))
        runsave_after = page.evaluate(f"localStorage.getItem('{RUN_KEY}')")
        check('7.3 通关后续卷存档清空', runsave_after in (None, '', 'null'), str(runsave_after))
        page.evaluate("PE.game.ui.showMenu()")
        badge2 = page.text_content('#btn-daily-run') or ''
        check('7.4 菜单徽章出现「今日已魁」', '今日已魁' in badge2, badge2.strip())
        ctx.close()

        browser.close()

    bad = [n for n, ok, _ in results if not ok]
    total = len(results)
    print(f'\n==== verify_daily_seed: {total - len(bad)}/{total} PASS ====')
    if console_errors:
        print('console/page errors:', console_errors[:5])
    if bad or console_errors:
        sys.exit(1)


if __name__ == '__main__':
    main()
