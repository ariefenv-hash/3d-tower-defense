#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_tower_upgrade.py — 塔升级链定标（upCost getter 修复后口径锁定）

修复前 bug：upCost 读 levels[level+1].upCost → 三系塔永远升不到 Lv3（末级属性死数据）。
修复后口径（与 config 数据语义一致：本条目 upCost = 升入下一级费用，末级 null=满级）：
  prism: 60 →+90→+144→ 满级（gain 1.15/1.32/1.58）
  frost: 50 →+75→+120→ 满级（dps 3/6/11）
  pulse: 70 →+105→+168→ 满级（dmg 13/23/38）
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_runsave import free_port, check, results  # noqa: E402
import verify_runsave as V  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402
import functools  # noqa: E402
from http.server import HTTPServer, SimpleHTTPRequestHandler  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main():
    port = free_port()

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    httpd = HTTPServer(('127.0.0.1', port), functools.partial(Quiet, directory=str(ROOT)))
    import threading
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(service_workers='block')
        page = ctx.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(f'http://127.0.0.1:{port}/', wait_until='load')
        try:
            page.wait_for_selector('#boot', state='detached', timeout=15000)
        except Exception:
            pass
        page.click('#btn-start-run')
        page.wait_for_function("window.PE && PE.game && PE.game.state === 'build'", timeout=10000)

        probe = page.evaluate("""() => {
          const g = window.PE.game;
          g.energy = 99999;
          const cells = [];
          for (let c = 0; c < 13; c++) for (let r = 0; r < 9; r++)
            if (g.map.canBuild(c, r)) cells.push([c, r]);
          let idx = 0;
          const trace = {};
          for (const type of ['prism', 'frost', 'pulse']) {
            const cell = cells[idx++];
            const ok = g.placeTower(type, cell[0], cell[1]);
            const t = g.towers.find(x => x.type === type);
            const steps = [{ spent: t.spent, lv: t.level, up: t.upCost,
                             stat: type === 'prism' ? t.lv.gain : (type === 'frost' ? t.lv.dps : t.lv.dmg) }];
            let ups = 0;
            while (g.upgradeTower(t)) { ups++; steps.push({ spent: t.spent, lv: t.level, up: t.upCost,
                             stat: type === 'prism' ? t.lv.gain : (type === 'frost' ? t.lv.dps : t.lv.dmg) }); }
            trace[type] = { ok, ups, finalLv: t.level, maxed: t.upCost === null,
                            sell: t.sellValue, spent: t.spent, steps };
          }
          return trace;
        }""")

        expect = {
            'prism': {'base': 60, 'ups': [90, 144], 'stats': [1.15, 1.32, 1.58]},
            'frost': {'base': 50, 'ups': [75, 120], 'stats': [3, 6, 11]},
            'pulse': {'base': 70, 'ups': [105, 168], 'stats': [13, 23, 38]},
        }
        for type_, e in expect.items():
            tr = probe[type_]
            check(f'{type_} 建造入账 {e["base"]}', tr['ok'] and tr['steps'][0]['spent'] == e['base'])
            check(f'{type_} 两级升满(费用 {e["ups"]})',
                  tr['ups'] == 2 and tr['maxed'] and tr['finalLv'] == 2
                  and [s['up'] for s in tr['steps']] == e['ups'] + [None],
                  str([s['up'] for s in tr['steps']]))
            stats = [s['stat'] for s in tr['steps']]
            check(f'{type_} 末级属性可达 {e["stats"][-1]}',
                  stats == e['stats'], str(stats))
            check(f'{type_} 回收=60%投入', tr['sell'] == round(tr['spent'] * 0.6))

        check('探针全程零 pageerror', len(errors) == 0, '; '.join(errors[:3]))
        browser.close()
    httpd.shutdown()

    fails = [r for r in V.results if not r[1]]
    print(f"\n===== PROBE {'PASS' if not fails else 'FAIL'} · {len(V.results) - len(fails)}/{len(V.results)} =====")
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
