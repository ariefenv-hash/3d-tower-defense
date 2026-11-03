#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_runsave.py — 对局存档/续卷系统无头验证（PRISM ECHO）

覆盖链路：
  1. 全新菜单无续卷按钮、无存档键
  2. 开局即落盘（build 态 runsave v1 快照字段齐全）
  3. 布防/升级/遗物/词缀/统计 快照一致性
  4. 刷新后菜单出现「续卷」按钮、启卷降级为「启新卷」
  5. 续卷恢复：星图按 seed 逐格复现（pathSet 全等）、布防等级/能量/词缀/印匣计数全还原
  6. 续卷后可正常开波（星图与波次系统在恢复局上工作）
  7. 元存档 bestWave 照常记账
  8. 波次中不落盘：关页回退到最近备战期（存档 wave 不前移）
  9. 星核沉眠清档：续卷存档随之作废
 10. 清档后菜单回到「启 卷」主按钮
 11. 全程零 console error / pageerror

用法：python3 scripts/verify_runsave.py
（自起 http.server，无需外部服务；chromium 由 playwright 提供）
"""
import json
import socket
import sys
import threading
import functools
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
RUN_KEY = 'prism-echo-runsave-v1'
META_KEY = 'prism-echo-save-v1'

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
        ctx = browser.new_context(service_workers='block', viewport={'width': 1280, 'height': 800})
        page = ctx.new_page()
        page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
        page.on('pageerror', lambda e: console_errors.append(str(e)))

        def goto_menu():
            page.goto(base, wait_until='load')
            try:
                page.wait_for_selector('#boot', state='detached', timeout=15000)
            except Exception:
                pass  # 兑底脚本兜底移除，不阻塞断言
            page.wait_for_selector('#btn-start-run', timeout=10000)

        def runsave():
            return page.evaluate(f"JSON.parse(localStorage.getItem('{RUN_KEY}'))")

        # ---------- T1 全新菜单 ----------
        goto_menu()
        has_resume = page.locator('#btn-resume-run').count()
        check('T1a 全新菜单无续卷按钮', has_resume == 0)
        check('T1b 全新无对局存档', runsave() is None)
        check('T1c 启卷为主按钮', 'btn-primary' in (page.get_attribute('#btn-start-run', 'class') or ''))

        # ---------- T2 开局 + 布防升级 + 落盘 ----------
        page.click('#btn-start-run')
        page.wait_for_function("window.PE && PE.game && PE.game.state === 'build'", timeout=10000)
        placed = page.evaluate("""() => {
          const g = window.PE.game;
          const cells = [];
          for (let c = 0; c < 13; c++) for (let r = 0; r < 9; r++)
            if (g.map.canBuild(c, r)) cells.push([c, r]);
          g.energy = 800;  // 作弊能量：覆盖建造+升级组合
          const a = g.placeTower('prism', cells[0][0], cells[0][1]);
          const b = g.placeTower('pulse', cells[1][0], cells[1][1]);
          g.upgradeTower(g.towers[0]);
          g.upgradeTower(g.towers[0]);   // prism → Lv3(下标2)
          return { a: a.ok, b: b.ok, seed: g.seed,
                   path: Array.from(g.map.pathSet).sort(),
                   towers: g.towers.map(t => ({ t: t.type, c: t.col, r: t.row, lv: t.level })) };
        }""")
        check('T2a 布防两塔成功', placed['a'] and placed['b'])
        snap = runsave()
        check('T2b 开局即落盘 v1 快照', bool(snap) and snap.get('v') == 1)
        check('T2c 快照 seed/布防一致',
              snap and snap['seed'] == placed['seed']
              and len(snap['towers']) == 2
              and sorted(t['level'] for t in snap['towers']) == [0, 2],
              json.dumps(snap.get('towers') if snap else None))

        # ---------- T3 遗物/词缀/统计 快照 ----------
        pre = page.evaluate("""() => {
          const g = window.PE.game;
          g.ownedRelics.add('beam_dmg'); g.relicPicks.push('beam_dmg');
          g.mods.beamDmg *= 1.3;
          g.stats.kills = 42;
          PE.saveRun(g);
          return { energy: g.energy, beamDmg: g.mods.beamDmg,
                   path: Array.from(g.map.pathSet).sort(),
                   savedWave: g.wave };
        }""")
        snap = runsave()
        check('T3a 遗物拾取史入档', snap and snap['relicPicks'] == ['beam_dmg'])
        check('T3b 词缀/能量/统计快照一致',
              snap and abs(snap['mods']['beamDmg'] - pre['beamDmg']) < 1e-9
              and snap['energy'] == round(pre['energy']) and snap['stats']['kills'] == 42
              and snap['wave'] == 0)
        saved_energy = snap['energy']
        saved_seed = snap['seed']

        # ---------- T4 刷新后菜单 + 续卷恢复 ----------
        page.reload(wait_until='load')
        page.wait_for_selector('#btn-resume-run', timeout=10000)
        label = page.text_content('#btn-resume-run').strip()
        check('T4a 续卷按钮文案', '续卷' in label and '第 1 波前' in label, label)
        check('T4b 启卷降级为启新卷', '启新卷' in (page.text_content('#btn-start-run') or ''))
        page.click('#btn-resume-run')
        page.wait_for_function("window.PE && PE.game && PE.game.state === 'build'", timeout=10000)
        restored = page.evaluate("""() => {
          const g = window.PE.game;
          return { state: g.state, wave: g.wave, endless: g.endless,
                   energy: g.energy, beamDmg: g.mods.beamDmg,
                   seed: g.seed, countdown: g.buildCountdown,
                   towers: g.towers.map(t => ({ t: t.type, c: t.col, r: t.row, lv: t.level })),
                   path: Array.from(g.map.pathSet).sort(),
                   picks: g.relicPicks, owned: Array.from(g.ownedRelics),
                   kills: g.stats.kills,
                   relicDom: !!document.querySelector('.relic-icon[data-id="beam_dmg"]'),
                   nextLabel: document.getElementById('btn-next-wave').textContent,
                   dotCur: document.querySelector('#wave-dots .wd').classList.contains('cur') };
        }""")
        check('T4c 续卷态/波次/不限时备战', restored['state'] == 'build' and restored['wave'] == 0
              and restored['endless'] is False and restored['countdown'] is None)
        check('T4d 星图按 seed 逐格复现', restored['path'] == pre['path'] and restored['seed'] == saved_seed)
        check('T4e 布防等级还原', restored['towers'] == placed['towers'],
              json.dumps(restored['towers']))
        check('T4f 能量/词缀/统计还原', restored['energy'] == saved_energy
              and abs(restored['beamDmg'] - pre['beamDmg']) < 1e-9 and restored['kills'] == 42)
        check('T4g 遗物印匣重挂', restored['picks'] == ['beam_dmg']
              and restored['owned'] == ['beam_dmg'] and restored['relicDom'])
        check('T4h HUD 开波钮/波点就位', '第 1 波' in restored['nextLabel'] and restored['dotCur'])

        # ---------- T5 续卷后可正常开波 ----------
        page.click('#btn-next-wave')
        page.wait_for_function("window.PE.game.state === 'wave'", timeout=5000)
        # 波一敌人可能被光束快速肃清：以「在场或已击杀」合计判定出怪发生
        page.wait_for_function(
            "window.PE.game.enemies.length > 0 || window.PE.game.stats.kills > 0",
            timeout=8000)
        processed = page.evaluate(
            "({e: window.PE.game.enemies.length, k: window.PE.game.stats.kills})")
        check('T5a 恢复局开波出怪', processed['e'] + processed['k'] > 0, str(processed))
        best_wave = page.evaluate(f"JSON.parse(localStorage.getItem('{META_KEY}')).bestWave")
        check('T5b 元存档 bestWave 记账', (best_wave or 0) >= 1, f'bestWave={best_wave}')

        # ---------- T6 波次中不落盘 ----------
        wave_in_game = page.evaluate("window.PE.game.wave")
        snap = runsave()
        check('T6 波次中存档不前移', snap and snap['wave'] == 0 and wave_in_game == 1,
              f"saveWave={snap and snap['wave']} gameWave={wave_in_game}")
        page.reload(wait_until='load')
        page.wait_for_selector('#btn-resume-run', timeout=10000)
        page.click('#btn-resume-run')
        page.wait_for_function("window.PE.game.state === 'build'", timeout=10000)
        back_wave = page.evaluate("window.PE.game.wave")
        back_towers = page.evaluate("window.PE.game.towers.length")
        check('T6b 关页回退到最近备战期且布防仍在', back_wave == 0 and back_towers == 2)

        # ---------- T7 星核沉眠清档 ----------
        page.evaluate("window.PE.game.damageCore(9999)")
        page.wait_for_function("window.PE.game.state === 'over'", timeout=5000)
        check('T7a 败局清续卷存档', runsave() is None)
        lose_visible = page.locator('.end-title.lose').count()
        check('T7b 败局面板在', lose_visible == 1)

        # ---------- T8 清档后菜单回到新局 ----------
        page.evaluate("window.PE.game.ui.showMenu()")
        page.wait_for_selector('#btn-start-run', timeout=5000)
        check('T8a 无续卷按钮且启卷复位',
              page.locator('#btn-resume-run').count() == 0
              and '启 卷' in (page.text_content('#btn-start-run') or ''))
        page.click('#btn-start-run')
        page.wait_for_function("window.PE.game.state === 'build'", timeout=10000)
        new_seed = page.evaluate("window.PE.game.seed")
        check('T8b 新局重新落盘且 seed 更替', runsave() is not None and new_seed != saved_seed)

        # ---------- T9 零异常 ----------
        check('T9 全程零 console/page 错误', len(console_errors) == 0,
              '; '.join(console_errors[:3]))

        browser.close()
    httpd.shutdown()

    fails = [r for r in results if not r[1]]
    print(f"\n===== VERIFY {'PASS' if not fails else 'FAIL'} · {len(results) - len(fails)}/{len(results)} =====")
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
