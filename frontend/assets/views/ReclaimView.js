const ReclaimView = {
  props: ["api"],
  data() {
    return {
      items: [],
      gaps: [],
      q: "",
      err: "",
      msg: "",
      holdErr: "",
      reconErr: "",
      busy: false,
      holdForm: { batch_no: "RC-TG-01", side: "reclaim", value: null },
      reconForm: {},
    };
  },
  methods: {
    async load() {
      this.err = "";
      try {
        const r = await this.api("/api/mes/reclaim?q=" + encodeURIComponent(this.q));
        this.items = r.items || [];
        if (!this.holdForm.batch_no && this.items.length) {
          this.holdForm.batch_no = this.items[0].batch_no;
        }
      } catch (e) { this.err = String(e.message || e); }
    },
    async loadGaps() {
      try {
        const r = await this.api("/api/mes/wet-align/gaps");
        this.gaps = r.items || [];
        for (const g of this.gaps) {
          if (!this.reconForm[g.id]) this.reconForm[g.id] = { wet: null, rec: null };
        }
      } catch (e) { this.reconErr = String(e.message || e); }
    },
    sideZh(s) { return s === "wet" ? "湿重路" : "回收路"; },
    lampText(lamp) {
      return lamp === "green" ? "已对齐" : lamp === "red" ? "未对齐" : "无对齐笔";
    },
    async holdGap() {
      this.holdErr = "";
      this.msg = "";
      const v = Number(this.holdForm.value);
      if (!v || v <= 0) { this.holdErr = "请输入有效的单边克重"; return; }
      this.busy = true;
      try {
        const r = await this.api("/api/mes/wet-align/yi/hold", {
          method: "POST",
          body: JSON.stringify({
            batch_no: this.holdForm.batch_no,
            side: this.holdForm.side,
            value: v,
            actor: "page_scale",
          }),
        });
        this.msg = `差额 ${r.gap_g}g 已入影子扣留匣 #${r.gap_id}；正式两栏保持旧值，对齐灯保持未齐。`;
        this.holdForm.value = null;
        await this.load();
        await this.loadGaps();
      } catch (e) { this.holdErr = String(e.message || e); }
      finally { this.busy = false; }
    },
    async reconcile(g) {
      this.reconErr = "";
      this.msg = "";
      const f = this.reconForm[g.id] || {};
      const body = { gap_id: g.id, actor: "page_scale" };
      if (f.wet !== null && f.wet !== "" && !Number.isNaN(Number(f.wet))) body.wet_g = Number(f.wet);
      if (f.rec !== null && f.rec !== "" && !Number.isNaN(Number(f.rec))) body.reclaim_g = Number(f.rec);
      try {
        const r = await this.api("/api/mes/wet-align/yi/reconcile", {
          method: "POST",
          body: JSON.stringify(body),
        });
        this.msg = `匣 #${g.id} 差额补平，两侧克重已在同一事务原子升正，对齐灯：${this.lampText(r.pair.lamp)}。`;
        await this.load();
        await this.loadGaps();
      } catch (e) { this.reconErr = `补平升正被拒：${String(e.message || e)}（差额仍在扣留匣）`; }
    },
  },
  async mounted() { await this.load(); await this.loadGaps(); },
  template: `
  <section>
    <div class="mes-filter-bar">
      <label>桶号/批号<input v-model="q" @keyup.enter="load" placeholder="如 PAIL-L1-09 / RC-TG-01" /></label>
      <button @click="load">查询回收釉</button>
      <button class="ghost-btn" @click="loadGaps">刷新影子扣留匣</button>
    </div>
    <p class="err" v-if="err">{{ err }}</p>
    <p class="ok-msg" v-if="msg">{{ msg }}</p>

    <div class="f14-lamp-board" v-for="b in items" :key="b.batch_no">
      <div class="lamp-line">
        <span class="lamp-dot" :class="'lamp-' + (b.align_lamp || 'gray')"></span>
        <strong>{{ b.batch_no }} · 桶 {{ b.pail_no }} · 线 {{ b.line_code }}</strong>
        <span class="lamp-tag" :class="'lamp-tag-' + (b.align_lamp || 'gray')">{{ b.aligned_label || lampText(b.align_lamp) }}</span>
      </div>
      <div class="f14-nums">
        批次湿重 <b>{{ b.wet_g }}</b> g ｜ 回收数 <b>{{ b.reclaim_g }}</b> g
        ｜ 湿重 − 回收 = <b>{{ b.wet_minus_reclaim }}</b> g ｜ 九十五档 <b>{{ b.tier_g }}</b> g
        <span v-if="b.open_gap_id" class="f14-gap">｜ 扣留差额匣 #{{ b.open_gap_id }}（{{ b.gap_g }} g）</span>
      </div>
      <div class="f14-reasons" v-if="b.align_reasons && b.align_reasons.length">
        <div v-for="(r, i) in b.align_reasons" :key="i">· {{ r }}</div>
      </div>
    </div>

    <div class="mes-table-wrap">
      <table class="mes-data">
        <thead><tr><th>回收批号</th><th>桶号</th><th>线别</th><th>湿釉g</th><th>回收g</th><th>湿−收</th><th>对齐标记（服务端重算）</th></tr></thead>
        <tbody>
          <tr v-for="b in items" :key="b.batch_no">
            <td>{{ b.batch_no }}</td>
            <td>{{ b.pail_no }}</td>
            <td>{{ b.line_code }}</td>
            <td>{{ b.wet_g }}</td>
            <td>{{ b.reclaim_g }}</td>
            <td>{{ b.wet_minus_reclaim }}</td>
            <td>
              <span class="lamp-dot" :class="'lamp-' + (b.align_lamp || 'gray')"></span>
              {{ b.aligned_label || lampText(b.align_lamp) }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="f14-panel">
      <h3>乙写法 · 对不齐的差额只进影子扣留匣（两侧栏升正前保持旧值）</h3>
      <div class="mes-filter-bar">
        <label>回收批
          <select v-model="holdForm.batch_no">
            <option v-for="b in items" :key="b.batch_no" :value="b.batch_no">{{ b.batch_no }} / {{ b.pail_no }}</option>
          </select>
        </label>
        <label>单边改写
          <select v-model="holdForm.side">
            <option value="reclaim">只改回收克重（回收釉服务）</option>
            <option value="wet">只改湿重（淋釉线服务）</option>
          </select>
        </label>
        <label>新克重 g<input type="number" step="0.1" v-model.number="holdForm.value" placeholder="如 96" /></label>
        <button @click="holdGap" :disabled="busy">差额入扣留匣</button>
      </div>
      <p class="err" v-if="holdErr">{{ holdErr }}</p>
    </div>

    <div class="f14-panel">
      <h3>影子扣留匣 · wet_align_gap —— 差额补平后原子升正</h3>
      <div class="mes-table-wrap" v-if="gaps.length">
        <table class="mes-data">
          <thead><tr><th>匣号</th><th>对齐笔</th><th>单边</th><th>差额g</th><th>状态</th><th>补平湿重g（留空用拟值）</th><th>补平回收g</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="g in gaps" :key="g.id">
              <td>#{{ g.id }}</td>
              <td>{{ g.payload_obj.batch_no }} / {{ g.payload_obj.pail_no }}</td>
              <td>{{ sideZh(g.payload_obj.side) }}</td>
              <td>{{ g.payload_obj.gap_g }}</td>
              <td>
                <span :class="g.promoted ? 'lamp-text-green' : 'lamp-text-red'">
                  {{ g.promoted ? "已原子升正" : "扣留中·灯灭" }}
                </span>
              </td>
              <td><input class="f14-num-input" type="number" step="0.1" v-model.number="reconForm[g.id].wet"
                    :placeholder="String((g.payload_obj.proposed || {}).wet_g ?? '')" :disabled="!!g.promoted" /></td>
              <td><input class="f14-num-input" type="number" step="0.1" v-model.number="reconForm[g.id].rec"
                    :placeholder="String((g.payload_obj.proposed || {}).reclaim_g ?? '')" :disabled="!!g.promoted" /></td>
              <td><button class="mini-btn" v-if="!g.promoted" @click="reconcile(g)">补平升正</button><span v-else>—</span></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="f14-dim" v-else>扣留匣暂无 wet_align_gap 差额。</p>
      <p class="err" v-if="reconErr">{{ reconErr }}</p>
    </div>
  </section>
  `,
};
