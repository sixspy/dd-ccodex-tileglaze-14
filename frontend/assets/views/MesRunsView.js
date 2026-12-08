const MesRunsView = {
  props: ["api"],
  data() {
    return {
      items: [],
      summary: {},
      filters: { status: "", q: "", car: "" },
      sortKey: "id",
      sortDir: -1,
      expandedId: null,
      detail: null,
      loading: false,
      err: "",
      alignForm: { wet_g: null, reclaim_g: null },
      alignMsg: "",
      alignErr: "",
      alignBusy: false,
    };
  },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      this.err = "";
      try {
        const q = new URLSearchParams();
        if (this.filters.status) q.set("status", this.filters.status);
        if (this.filters.q) q.set("q", this.filters.q);
        if (this.filters.car) q.set("car", this.filters.car);
        const r = await this.api("/api/mes/runs?" + q.toString());
        this.items = r.items || [];
        this.summary = r.summary || {};
      } catch (e) { this.err = String(e.message || e); }
      finally { this.loading = false; }
    },
    sortedItems() {
      const k = this.sortKey;
      const d = this.sortDir;
      return [...this.items].sort((a, b) => {
        const av = a[k] ?? "";
        const bv = b[k] ?? "";
        if (av < bv) return -1 * d;
        if (av > bv) return 1 * d;
        return 0;
      });
    },
  setSort(key) {
      if (this.sortKey === key) this.sortDir *= -1;
      else { this.sortKey = key; this.sortDir = 1; }
    },
    async toggleRow(row) {
      if (this.expandedId === row.id) {
        this.expandedId = null;
        this.detail = null;
        return;
      }
      this.expandedId = row.id;
      this.alignMsg = "";
      this.alignErr = "";
      try {
        this.detail = await this.api("/api/mes/runs/" + row.id);
        const run = this.detail.run || {};
        this.alignForm = {
          wet_g: run.wet_g ?? null,
          reclaim_g: run.reclaim_g ?? 95,
        };
      } catch (e) {
        this.detail = { error: String(e.message || e) };
      }
    },
    lampText(lamp) {
      return lamp === "green" ? "已对齐" : lamp === "red" ? "未对齐" : "无对齐笔";
    },
    async submitJia() {
      this.alignErr = "";
      this.alignMsg = "";
      this.alignBusy = true;
      try {
        const r = await this.api("/api/mes/wet-align/jia", {
          method: "POST",
          body: JSON.stringify({
            run_id: this.detail.run.id,
            wet_g: Number(this.alignForm.wet_g),
            reclaim_g: Number(this.alignForm.reclaim_g),
            actor: "page_glaze_line",
            route: "mes_runs_page_jia",
          }),
        });
        this.alignMsg = `甲写法同笔落账成功 txn=${r.txn_id}：湿重 ${r.pair.wet_g}g / 回收 ${r.pair.reclaim_g}g 一起变，对齐灯${this.lampText(r.pair.lamp)}。`;
        await this.load();
        this.detail = await this.api("/api/mes/runs/" + this.detail.run.id);
        const run = this.detail.run || {};
        this.alignForm = { wet_g: run.wet_g ?? null, reclaim_g: run.reclaim_g ?? 95 };
      } catch (e) {
        this.alignErr = String(e.message || e);
      } finally {
        this.alignBusy = false;
      }
    },
    statusLabel(s) {
      const m = {
        draft: "草稿", spraying: "淋釉中", kiln_wait: "待进窑",
        kiln_in: "窑内", kiln_out: "已出窑", qc_pass: "合格", qc_hold: "扣留", closed: "结案",
      };
      return m[s] || s;
    },
  },
  template: `
  <section>
    <div class="mes-filter-bar">
      <label>状态<select v-model="filters.status"><option value="">全部</option>
        <option v-for="s in ['draft','spraying','kiln_wait','kiln_in','kiln_out','qc_pass','qc_hold','closed']" :key="s" :value="s">{{ statusLabel(s) }}</option>
      </select></label>
      <label>窑车号<input v-model="filters.car" placeholder="如 K-08" /></label>
      <label>关键词<input v-model="filters.q" placeholder="批次号/釉号" /></label>
      <button @click="load">查询</button>
    </div>
    <p v-if="loading">加载中…</p>
    <p class="err" v-if="err">{{ err }}</p>
    <div class="mes-table-wrap" v-if="!loading">
      <table class="mes-data">
        <thead>
          <tr>
            <th @click="setSort('run_no')">批次号</th>
            <th @click="setSort('car_no')">窑车</th>
            <th @click="setSort('status')">状态</th>
            <th @click="setSort('viscosity_cp')">粘度cP</th>
            <th @click="setSort('wet_g')">湿釉g</th>
            <th>对齐灯</th>
            <th>釉号</th>
            <th @click="setSort('created_at')">创建</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in sortedItems()" :key="row.id">
            <tr class="data-row" @click="toggleRow(row)">
              <td>{{ row.run_no }}</td>
              <td>{{ row.car_no }}</td>
              <td><span class="status-pill" :class="row.status">{{ statusLabel(row.status) }}</span></td>
              <td>{{ row.viscosity_cp }}</td>
              <td>{{ row.wet_g }}</td>
              <td>
                <span class="lamp-dot" :class="'lamp-' + (row.align_lamp || 'gray')"></span>
                {{ lampText(row.align_lamp) }}
              </td>
              <td>{{ row.glaze_code }}</td>
              <td>{{ row.created_at && row.created_at.slice(0,19) }}</td>
            </tr>
            <tr v-if="expandedId === row.id" class="expanded-row">
              <td colspan="8">
                <div class="detail-panel" v-if="detail && detail.run">
                  <h3>批次明细 · {{ detail.run.run_no }}</h3>
                  <div class="detail-grid">
                    <div v-for="(v,k) in detail.run" :key="k"><strong>{{ k }}</strong>: {{ v }}</div>
                  </div>

                  <div class="f14-panel" style="margin-top:1rem">
                    <h3>tileglaze-14 · 甲写法同笔对齐（湿重与回收克重同一事务，缺一即整笔失败）</h3>
                    <div class="mes-filter-bar">
                      <label>湿釉克重 g<input type="number" step="0.1" v-model.number="alignForm.wet_g" /></label>
                      <label>回收克重 g（PAIL-L1-09 九十五档 95）<input type="number" step="0.1" v-model.number="alignForm.reclaim_g" /></label>
                      <button @click="submitJia" :disabled="alignBusy">同笔提交（两侧一起变）</button>
                    </div>
                    <p class="ok-msg" v-if="alignMsg">{{ alignMsg }}</p>
                    <p class="err" v-if="alignErr">{{ alignErr }}</p>
                    <p class="f14-dim">口径：只改湿重一边会被拒绝且正式两侧不增；喷釉位喷枪枪重不参与本笔对齐。</p>
                  </div>

                  <h3 style="margin-top:1rem">同笔对齐记录 align_pairs</h3>
                  <pre style="font-size:0.8rem;max-height:8rem;overflow:auto">{{ JSON.stringify(detail.align_pairs, null, 2) }}</pre>
                  <h3>事件</h3>
                  <pre style="font-size:0.8rem;max-height:8rem;overflow:auto">{{ JSON.stringify(detail.events, null, 2) }}</pre>
                  <h3>色差样</h3>
                  <pre style="font-size:0.8rem">{{ JSON.stringify(detail.delta_samples, null, 2) }}</pre>
                  <h3>联检闸（只读）</h3>
                  <ul style="font-size:0.85rem;padding-left:1.2rem">
                    <li v-for="c in (detail.panel_checks || [])" :key="c.code" :style="{color: c.ok ? 'var(--accent)' : 'var(--danger)'}">
                      {{ c.message }}
                    </li>
                  </ul>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
    <p style="margin-top:0.75rem;font-size:0.8rem;color:var(--fg-dim)">状态汇总：{{ JSON.stringify(summary) }}</p>
  </section>
  `,
};
