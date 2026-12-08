const BoothsView = {
  props: ["api"],
  data() { return { items: [], err: "" }; },
  async mounted() {
    try {
      const r = await this.api("/api/mes/booths");
      this.items = r.items || [];
    } catch (e) { this.err = String(e.message || e); }
  },
  template: `
  <section>
    <div class="mes-filter-bar">
      <span class="f14-dim">喷釉位只管理喷枪对中与占用；喷枪枪重（gun_weight_g）仅作工位记录，
      <b>不参与 tileglaze-14 湿釉克重与回收釉的同笔对齐</b>，本页不提供克重改写。</span>
    </div>
    <div class="mes-table-wrap">
      <table class="mes-data">
        <thead><tr><th>喷釉位</th><th>喷枪对中</th><th>枪重g（只读）</th><th>占用</th></tr></thead>
        <tbody>
          <tr v-for="b in items" :key="b.booth_code">
            <td>{{ b.booth_code }}</td>
            <td>{{ b.gun_centered ? "是" : "否" }}</td>
            <td>{{ b.gun_weight_g ?? "—" }}</td>
            <td>{{ b.holder || "—" }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p class="err" v-if="err">{{ err }}</p>
  </section>
  `,
};
