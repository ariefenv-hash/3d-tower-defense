/* =====================================================
 * game.js — 游戏主控（状态机 / 经济 / 特效池 / 胜负）
 *
 * 状态流：menu → build ⇄ wave → relic → build → …
 *         → over（失败 / 15波通关 → 可转入无尽模式）
 *
 * 对局存档：备战阶段（build）自动落盘，关页后可从主菜单「续卷」恢复；
 * 星图由 seed 程序化重建（rng 只被 map.generate 消耗，同 seed 同图），
 * 局内状态（能量/星核/词缀/遗物/布防）快照直还，波次中不落盘。
 * ===================================================== */
(function () {
  'use strict';
  window.PE = window.PE || {};
  const U = PE.utils, C = PE.CONFIG;

  /* ============ 本地存档（最高纪录 / 通关次数 / 设置偏好） ============
   * localStorage 在隐私模式 / file:// 某些浏览器下可能抛错，全部静默兑底 */
  const SAVE_KEY = 'prism-echo-save-v1';
  PE.loadSave = function () {
    try { return JSON.parse(localStorage.getItem(SAVE_KEY)) || {}; }
    catch (e) { return {}; }
  };
  PE.writeSave = function (data) {
    try { localStorage.setItem(SAVE_KEY, JSON.stringify(data)); } catch (e) { /* 静默 */ }
  };

  /** 本地日期串 YYYY-MM-DD（每日试炼种子源；随本地时区零点换日，非 UTC） */
  PE.localDateStr = function () {
    const d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0')
      + '-' + String(d.getDate()).padStart(2, '0');
  };

  /* ============ 对局存档（中途续卷） ============
   * 存档点＝备战阶段：开局、每次布防/升级/回收、每进入备战期（拾遗后/无尽续卷）时刷新；
   * 波次进行中不落盘——关页最多回退到最近一次备战期，该波重打且奖励不重复。
   * 星图由 seed 重建：game.rng 只被 map 生成/装饰消耗，waves/relics 等普通模式全用
   * Math.random，同 seed 必得同图；每日试炼局（daily）waves/relics 改走 game.rng 种子流（同日同序列）。
   * localStorage 不可用时全部静默兑底（与元存档同策）。 */
  const RUN_KEY = 'prism-echo-runsave-v1';
  PE.loadRunSave = function () {
    try {
      const s = JSON.parse(localStorage.getItem(RUN_KEY));
      return (s && s.v === 1 && typeof s.seed === 'number') ? s : null;
    } catch (e) { return null; }
  };
  PE.writeRunSave = function (data) {
    try { localStorage.setItem(RUN_KEY, JSON.stringify(data)); } catch (e) { /* 静默 */ }
  };
  PE.clearRunSave = function () {
    try { localStorage.removeItem(RUN_KEY); } catch (e) { /* 静默 */ }
  };

  /** 序列化当前对局（仅 build 态有意义；menu/over 无局可存返回 null） */
  PE.serializeRun = function (g) {
    if (!g.map || g.state !== 'build') return null;
    return {
      v: 1,
      savedAt: Date.now(),
      seed: g.seed >>> 0,
      wave: g.wave,
      endless: g.endless,
      daily: g.daily || null,   // 每日试炼标记随快照直还（续卷保日期种子与系数）
      energy: Math.round(g.energy),
      coreHp: g.coreHp,
      coreMax: g.coreMax,
      mods: JSON.parse(JSON.stringify(g.mods)),
      relicPicks: g.relicPicks.slice(),
      stats: Object.assign({}, g.stats),
      towers: g.towers.map(t => ({ type: t.type, col: t.col, row: t.row, level: t.level }))
    };
  };

  /** 若正处于备战期则刷新对局存档（各存档点统一走这里） */
  PE.saveRun = function (g) {
    const snap = PE.serializeRun(g);
    if (snap) PE.writeRunSave(snap);
  };

  /* ============ 粒子特效池 ============ */
  PE.Fx = class {
    constructor(scene) {
      this.scene = scene;
      this.parts = [];
      const geo = new THREE.BoxGeometry(0.1, 0.1, 0.1);
      for (let i = 0; i < 140; i++) {
        const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({
          color: 0xffffff, transparent: true,
          blending: THREE.AdditiveBlending, depthWrite: false
        }));
        m.visible = false;
        scene.add(m);
        this.parts.push({ mesh: m, life: 0, t: 0, vx: 0, vy: 0, vz: 0 });
      }
      this.rings = [];
      const rGeo = new THREE.RingGeometry(0.88, 1, 40);
      for (let i = 0; i < 16; i++) {
        const m = new THREE.Mesh(rGeo, new THREE.MeshBasicMaterial({
          color: 0xffffff, transparent: true, opacity: 0.8,
          side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false
        }));
        m.rotation.x = -Math.PI / 2;
        m.visible = false;
        scene.add(m);
        this.rings.push({ mesh: m, life: 0, t: 0, maxR: 2 });
      }
    }

    burst(x, y, z, color, n, speed) {
      n = n || 8; speed = speed || 2.5;
      for (let i = 0; i < n; i++) {
        let p = null;
        for (const q of this.parts) { if (q.life <= 0) { p = q; break; } }
        if (!p) return;
        p.mesh.visible = true;
        p.mesh.position.set(x, y, z);
        p.mesh.material.color.setHex(color);
        p.mesh.material.opacity = 1;
        p.mesh.scale.setScalar(0.7 + Math.random() * 0.9);
        const a = Math.random() * Math.PI * 2;
        p.vx = Math.cos(a) * speed * (0.4 + Math.random() * 0.7);
        p.vz = Math.sin(a) * speed * (0.4 + Math.random() * 0.7);
        p.vy = 0.5 + Math.random() * 1.7;
        p.t = p.life = 0.45 + Math.random() * 0.3;
      }
    }

    flash(x, y, z, color) { this.burst(x, y, z, color, 1, 0.8); }

    ring(x, z, color, level) {
      for (const r of this.rings) {
        if (r.life <= 0) {
          r.mesh.visible = true;
          r.mesh.position.set(x, 0.12, z);
          r.mesh.material.color.setHex(color);
          r.t = r.life = 0.5;
          r.maxR = 0.9 + (level || 1) * 0.5;
          return;
        }
      }
    }

    update(dt) {
      for (const p of this.parts) {
        if (p.life <= 0) continue;
        p.life -= dt;
        if (p.life <= 0) { p.mesh.visible = false; continue; }
        p.vy -= 5.5 * dt;
        p.mesh.position.x += p.vx * dt;
        p.mesh.position.y += p.vy * dt;
        p.mesh.position.z += p.vz * dt;
        if (p.mesh.position.y < 0.05) {
          p.mesh.position.y = 0.05;
          p.vy *= -0.35; p.vx *= 0.6; p.vz *= 0.6;
        }
        p.mesh.rotation.x += dt * 7;
        p.mesh.rotation.y += dt * 5;
        p.mesh.material.opacity = Math.min(1, p.life * 2.4);
      }
      for (const r of this.rings) {
        if (r.life <= 0) continue;
        r.life -= dt;
        if (r.life <= 0) { r.mesh.visible = false; continue; }
        const t = 1 - r.life / r.t;
        r.mesh.scale.setScalar(0.15 + t * r.maxR);
        r.mesh.material.opacity = 0.75 * (1 - t);
      }
    }

    clear() {
      for (const p of this.parts) { p.life = 0; p.mesh.visible = false; }
      for (const r of this.rings) { r.life = 0; r.mesh.visible = false; }
    }
  };

  /* ============ 游戏主类 ============ */
  PE.Game = class {
    constructor(sceneMgr) {
      this.scene = sceneMgr;
      this.fx = new PE.Fx(sceneMgr.scene);
      this.beams = new PE.BeamSystem(sceneMgr.scene, this);
      this.waves = new PE.WaveManager(this);
      this.ui = null;    // main.js 注入
      this.input = null;

      this.state = 'menu';
      this.endless = false;
      this.time = 0;
      this.map = null;
      this.rng = Math.random;
      this.daily = null;   // 每日试炼：{date, goldMul, waveSkip}（非每日恒为 null）

      // 暂停 / 倍速（对局控制）
      this.paused = false;
      this.speedMul = 1;           // 1 / 2 / 4
      this.newRecord = false;      // 本局是否刷新最高波次纪录

      this.towers = [];
      this.towerMap = new Map();   // "col,row" -> tower
      this.enemies = [];

      this.stats = { kills: 0, waves: 0, built: 0, relicCount: 0, leaked: 0 };
      this.ownedRelics = new Set();

      this._resetRun();
    }

    _resetRun() {
      this.energy = Math.floor(C.BUILD.startEnergy * (this.daily ? this.daily.goldMul : 1));
      this.coreMax = C.CORE.maxHp;
      this.coreHp = this.coreMax;
      this.wave = this.daily ? this.daily.waveSkip : 0;
      this.buildCountdown = null;
      this.selected = null;
      this.buildType = null;
      this.coreFlashT = 0;
      this.paused = false;
      this.speedMul = 1;
      this.newRecord = false;
      this.mods = {
        beamDmg: 1, beamChain: 0, beamSplits: 1, beamWidth: 1,
        beamNoDecay: false, prismGainBonus: 0, hasFocus: false, hasWidth: false,
        frostSlowBonus: 0, frostDpsMul: 1,
        pulseRateMul: 1, pulseDmgMul: 1,
        bountyMul: 1, interest: 0, buildCostMul: 1,
        enemySlowField: false, secondLife: false, secondLifeUsed: false,
        huntMul: 1, execMul: 1
      };
      this.relicPicks = [];       // 遗物拾取史（含残页重复；续卷时按此重挂印匣计数）
    }

    /* ---------- 对局控制：暂停 / 倍速 ---------- */
    /** 仅在 build / wave 态可暂停；返回暂停后的状态 */
    togglePause() {
      if (this.state !== 'build' && this.state !== 'wave') return this.paused;
      this.paused = !this.paused;
      return this.paused;
    }

    /** 1× → 2× → 4× → 1× 循环；返回当前倍速 */
    cycleSpeed() {
      this.speedMul = this.speedMul === 1 ? 2 : (this.speedMul === 2 ? 4 : 1);
      return this.speedMul;
    }

    /** 波次纪录：超过历史最高则写入存档并标记新纪录（开局即记，败在中途也算到达） */
    _recordWaveReach() {
      const s = PE.loadSave();
      const key = this.endless ? 'bestEndless' : 'bestWave';
      if (this.wave > (s[key] || 0)) { s[key] = this.wave; this.newRecord = true; PE.writeSave(s); }
    }

    /** 单局最高击杀记录 */
    _recordKills() {
      const s = PE.loadSave();
      if (this.stats.kills > (s.bestKills || 0)) { s.bestKills = this.stats.kills; PE.writeSave(s); }
    }

    /* ---------- 开局 / 重开 ---------- */
    startRun(opts) {
      opts = opts || {};
      // 清场
      if (this.map) { this.map.dispose(); this.map = null; } // 旧星图：移出场景并释放（防叠加/泄漏）
      for (const t of this.towers) t.dispose();
      this.towers = [];
      this.towerMap.clear();
      for (const e of this.enemies) e.dispose();
      this.enemies = [];
      PE.clearProjectiles(this);
      this.beams.clear();
      this.fx.clear();
      this.ownedRelics = new Set();
      this.stats = { kills: 0, waves: 0, built: 0, relicCount: 0, leaked: 0 };
      // 每日试炼：同日恒定答卷——seed = FNV-1a(YYYY-MM-DD)，星图/波次/遗物共享同一种子流
      this.daily = opts.daily
        ? { date: PE.localDateStr(), goldMul: C.DAILY.goldMul, waveSkip: C.DAILY.waveSkip }
        : null;
      this._resetRun();

      // 每局新的随机地图（Roguelike：程序化生成；每日试炼局由日期种子驱动，同日同图同卷）
      const seed = this.daily ? U.hashDate(this.daily.date) : U.randSeed();
      this.seed = seed;             // 存档重建星图的凭据（map 消耗 rng 的序列由它唯一决定）
      this.rng = U.makeRng(seed);
      this.map = new PE.GameMap(this.scene.scene, this.rng);
      this.map.buildVisuals();

      this.endless = false;
      this.state = 'build';
      this.beams.markDirty();

      if (this.ui) this.ui.onRunStart(seed);
      PE.sfx.wave();
      PE.saveRun(this);             // 开局即落盘：此时就可安全关页
    }

    /* ---------- 波次流转 ---------- */
    startWave() {
      if (this.state !== 'build') return;
      this.wave++;
      this._recordWaveReach();
      this.waves.setup(this.wave);
      this.waves.start();
      this.state = 'wave';
      this.buildCountdown = null;
      const hasBoss = C.WAVES[this.wave - 1] && C.WAVES[this.wave - 1].some(g => g.t === 'boss');
      if (hasBoss || (this.endless && this.wave % 5 === 0)) {
        if (this.ui) this.ui.toast('⚠ 湮灭核心逼近！', 'bad');
        PE.sfx.boss();
      } else {
        PE.sfx.wave();
      }
      if (this.ui) this.ui.onWaveStart();
    }

    _endWave() {
      this.state = 'relic';
      this.stats.waves = this.wave;

      // 波次奖励 + 利息
      let reward = C.WAVE_REWARD.base + this.wave * C.WAVE_REWARD.per;
      if (this.mods.interest > 0) {
        reward += Math.min(Math.floor(this.energy * this.mods.interest), 40);
      }
      this.energy += reward;
      if (this.ui) {
        this.ui.toast(`波次奖励 +${reward} 能量`, 'gold');
        this.ui.refresh();
      }

      // 通关判定
      if (this.wave >= C.MAX_WAVE && !this.endless) {
        const s = PE.loadSave();
        s.wins = (s.wins || 0) + 1;
        if (this.daily) {         // 每日魁首归档：dailyDone[YYYY-MM-DD] = true（菜单徽章消费）
          s.dailyDone = s.dailyDone || {};
          s.dailyDone[this.daily.date] = true;
        }
        PE.writeSave(s);
        PE.clearRunSave();          // 本卷已完结：清续卷存档，防「续卷」复活已通关的局
        this._recordKills();
        PE.sfx.win();
        if (this.ui) this.ui.showVictory(this.stats);
        this.state = 'over';
        return;
      }

      // Roguelike 三选一（无尽后期遗物拾尽时 offer 会自动补星屑残页，永不返空）
      const choices = PE.relics.offer(this, 3);
      if (this.ui) this.ui.showRelicChoices(choices);
    }

    pickRelic(relic) {
      relic.apply(this);
      this.ownedRelics.add(relic.id);
      this.relicPicks.push(relic.id);
      this.stats.relicCount++;
      PE.sfx.relic();
      if (this.ui) {
        this.ui.addRelicIcon(relic);
        this.ui.toast(`获得回响 · ${relic.name}`, 'gold');
      }
      this._enterBuildPhase();
    }

    /** 防御出口：无遗物可拾时直接进入备战（与 pickRelic 同一流转，
     *  保证任何情况下 'relic' 状态都有出路，杜绝流程锁死） */
    skipRelic() {
      this._enterBuildPhase();
    }

    _enterBuildPhase() {
      // 进入下一波准备
      this.state = 'build';
      this.buildCountdown = C.BUILD_TIME;
      if (this.ui) this.ui.onBuildPhase();
      PE.saveRun(this);             // 拾遗选定/跳过后的备战期：安全存档点
    }

    continueEndless() {
      this.endless = true;
      this.state = 'build';
      this.buildCountdown = null;
      if (this.ui) this.ui.onBuildPhase();
      PE.saveRun(this);             // 无尽长夜首备战期：同样可续
    }

    /* ---------- 续卷：从对局存档恢复（星图按 seed 精确重建） ---------- */
    resumeRun(save) {
      // 清场（与 startRun 同法：旧图旧塔移出并释放，防叠加/泄漏）
      if (this.map) { this.map.dispose(); this.map = null; }
      for (const t of this.towers) t.dispose();
      this.towers = [];
      this.towerMap.clear();
      for (const e of this.enemies) e.dispose();
      this.enemies = [];
      PE.clearProjectiles(this);
      this.beams.clear();
      this.fx.clear();
      this.ownedRelics = new Set();
      this.stats = { kills: 0, waves: 0, built: 0, relicCount: 0, leaked: 0 };
      this.daily = save.daily || null;   // 每日续卷：日期种子与系数随快照直还（须先于 _resetRun）
      this._resetRun();

      // 星图重建：同 seed 必得同图（路径/能量格/岩石逐格一致）
      const seed = save.seed >>> 0;
      this.seed = seed;
      this.rng = U.makeRng(seed);
      this.map = new PE.GameMap(this.scene.scene, this.rng);
      this.map.buildVisuals();

      // 局内状态快照直还
      this.wave = save.wave | 0;
      this.endless = !!save.endless;
      this.energy = save.energy;
      this.coreMax = save.coreMax || C.CORE.maxHp;
      this.coreHp = Math.min(save.coreHp, this.coreMax);
      if (save.mods) Object.assign(this.mods, save.mods);
      this.relicPicks = Array.isArray(save.relicPicks) ? save.relicPicks.slice() : [];
      this.ownedRelics = new Set(this.relicPicks);
      if (save.stats) Object.assign(this.stats, save.stats);

      // 布防重建：先立塔再补等级（tower.upgrade 只改 spent/level/mesh，不动能量）；
      // 倒计时置空＝不限时备战：续卷本就是回退到存档点，给足重排布防的时间
      this.buildCountdown = null;
      this.state = 'build';
      for (const td of (save.towers || [])) {
        if (!this.map.canBuild(td.col, td.row) || this.towerAt(td.col, td.row)) continue; // 配置变更兑底
        const t = new PE.Tower(this, td.type, td.col, td.row);
        for (let i = 0; i < (td.level | 0); i++) t.upgrade();
        this.towers.push(t);
        this.towerMap.set(t.col + ',' + t.row, t);
      }
      this.beams.markDirty();

      if (this.ui) this.ui.onResume(this);
      PE.sfx.wave();
      PE.saveRun(this);             // 续卷即刷新存档时间戳
    }

    /* ---------- 建造 ---------- */
    towerAt(col, row) { return this.towerMap.get(col + ',' + row) || null; }

    priceOf(type) {
      const def = C.TOWERS[type];
      return Math.round(def.cost * this.mods.buildCostMul);
    }

    placeTower(type, col, row) {
      if (!this.map.canBuild(col, row) || this.towerAt(col, row)) return { ok: false, why: 'blocked' };
      let cost = this.priceOf(type);
      if (this.map.isEnergy(col, row)) {
        cost = Math.round(cost * (1 - C.BUILD.energyTileDiscount));
      }
      if (this.energy < cost) return { ok: false, why: 'energy' };

      this.energy -= cost;
      const t = new PE.Tower(this, type, col, row);
      t.spent = cost;
      this.towers.push(t);
      this.towerMap.set(col + ',' + row, t);
      this.stats.built++;
      PE.sfx.place();
      this.beams.markDirty();
      if (this.ui) this.ui.refresh();
      PE.saveRun(this);             // 布防变更即刻落盘
      return { ok: true, cost };
    }

    upgradeTower(t) {
      const up = t.upCost;
      if (up === null) return false;
      const cost = Math.round(up * this.mods.buildCostMul);
      if (this.energy < cost) return false;
      this.energy -= cost;
      t.upgrade();
      PE.sfx.upgrade();
      this.beams.markDirty();
      if (this.ui) this.ui.refresh();
      PE.saveRun(this);             // 升级即刻落盘
      return true;
    }

    sellTower(t) {
      const val = t.sellValue;
      this.energy += val;
      t.dispose();
      this.towers.splice(this.towers.indexOf(t), 1);
      this.towerMap.delete(t.col + ',' + t.row);
      this.beams.markDirty();
      if (this.input) this.input.deselect();
      PE.sfx.sell();
      if (this.ui) {
        this.ui.toast(`回收 +${val} 能量`);
        this.ui.refresh();
      }
      PE.saveRun(this);             // 回收即刻落盘
      return val;
    }

    /* ---------- 敌人 / 伤害 ---------- */
    spawnEnemy(type, wave, at) {
      if (this.enemies.length > 90) return null;
      const e = new PE.Enemy(this, type, wave, at);
      this.enemies.push(e);
      return e;
    }

    onKill(e) {
      this.stats.kills++;
      const gain = Math.round(e.bounty * this.mods.bountyMul);
      this.energy += gain;
      PE.sfx.kill();
      if (e.isBoss) {
        PE.sfx.boss();
        this.fx.ring(e.x, e.z, 0xd0492f, 4);
        if (this.ui) this.ui.toast(`湮灭核心已被摧毁！+${gain} 能量`, 'gold');
      }
      if (this.ui) this.ui.refresh();
    }

    damageCore(n) {
      this.coreHp -= n;
      this.stats.leaked++;
      this.coreFlashT = 0.5;
      this.scene.shake(0.5);
      PE.sfx.leak();
      if (this.coreHp <= 0) {
        if (this.mods.secondLife && !this.mods.secondLifeUsed) {
          this.mods.secondLifeUsed = true;
          this.coreHp = 1;
          if (this.ui) this.ui.toast('☾ 备用核心生效：星核在崩溃边缘稳住了！', 'gold');
        } else {
          this.coreHp = 0;
          this._gameOver();
          return;
        }
      }
      if (this.ui) this.ui.refreshCore();
    }

    _gameOver() {
      this.state = 'over';
      PE.clearRunSave();            // 星核沉眠：续卷存档随之作废
      this._recordKills();
      PE.sfx.lose();
      this.scene.shake(1.1);
      this.fx.burst(this.map.coreGroup.position.x, 1, this.map.coreGroup.position.z, 0xd9c489, 40, 6);
      if (this.ui) this.ui.showDefeat(this.stats);
    }

    /* ---------- 主循环 ---------- */
    update(dt) {
      if (this.paused) return;   // 暂停：全部逻辑冻结（渲染仍在 main 循环中继续）
      this.time += dt;
      if (this.map) this.map.update(dt);
      this.scene.update(dt);
      this.fx.update(dt);

      // 星核受击闪烁
      if (this.coreFlashT > 0 && this.map && this.map.coreMesh) {
        this.coreFlashT -= dt;
        const k = Math.max(0, this.coreFlashT) / 0.5;
        this.map.coreMesh.material.emissive.setHSL(0.98, 0.9, 0.25 + 0.4 * k);
      }

      if (this.state === 'build') {
        if (this.buildCountdown !== null) {
          this.buildCountdown -= dt;
          if (this.buildCountdown <= 0) { this.startWave(); }
          else if (this.ui) this.ui.updateCountdown(this.buildCountdown);
        }
      }

      // 光束系统：建造阶段也持续渲染（放塔即时可见光路），无敌人时伤害自然为空
      if (this.map && (this.state === 'build' || this.state === 'wave')) {
        this.beams.update(dt);
      }

      if (this.state === 'wave') {
        this.waves.update(dt);

        // 重置减速标记（霜塔随后写入）
        for (const e of this.enemies) e.slowPct = 0;

        for (const t of this.towers) t.update(dt);
        for (const e of this.enemies) e.update(dt);

        // 清理死亡（分裂体已在 die() 中补入）
        for (let i = this.enemies.length - 1; i >= 0; i--) {
          if (this.enemies[i].dead) { this.enemies[i].dispose(); this.enemies.splice(i, 1); }
        }

        PE.updateProjectiles(this, dt);

        if (this.waves.done && this.enemies.length === 0 && this.state === 'wave') {
          this._endWave();
        }
      }
    }
  };
})();
