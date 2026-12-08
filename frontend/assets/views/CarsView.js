const CarsView = {
  props: ["api"],
  data() { return { items: [], err: "", msg: "", busyCar: "" }; },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.err = "";
      try {
        const r = await this.api("/api/mes/cars");
        this.items = r.items || [];
      } catch (e) { this.err = String(e.message || e); }
    },
    lampText(lamp) {
      return lamp === "green" ? "对齐绿·可接收" : lamp === "red" ? "未对齐·禁接收" : "无对齐笔";
    },
    async receive(c) {
      this.err = "";
      this.msg = "";
      this.busyCar = c.car_no;
      try {
        const r = await this.api(`/api/mes/cars/${encodeURIComponent(c.car_no)}/receive`, {
          method: "POST",
          body: JSON.stringify({ actor: "page_car_dispatch" }),
        });
        this.msg = `窑车 ${c.car_no} 已凭 ${r.alignment.run_no} 的同笔对齐绿灯接收装车。`;
        await this.load();
      } catch (e) {
        this.err = `窑车 ${c.car_no} 接收被拒：${String(e.message || e)}`;
      } finally { this.busyCar = ""; }
    },
  },
  template: `
  <section>
    <div class="mes-filter-bar">
      <button @click="load">刷新窑车</button>
      <span class="f14-dim">接收闸：车上批次湿重/回收对齐灯不绿的窑车一律不接收（tileglaze-14）。</span>
    </div>
    <p class="err" v-if="err">{{ err }}</p>
    <p class="ok-msg" v-if="msg">{{ msg }}</p>
    <div class="mes-table-wrap">
      <table class="mes-data">
        <thead><tr><th>窑车号</th><th>已清扫</th><th>窑压正常</th><th>装车态</th><th>挂接批次</th><th>对齐标记</th><th>备注</th><th>接收</th></tr></thead>
        <tbody>
          <tr v-for="c in items" :key="c.car_no">
            <td>{{ c.car_no }}</td>
            <td>{{ c.cleaned ? "是" : "否" }}</td>
            <td>{{ c.pressure_ok ? "是" : "否" }}</td>
            <td>{{ c.load_status }}</td>
            <td>{{ c.aligned_run_no || "—" }}</td>
            <td>
              <span class="lamp-dot" :class="'lamp-' + (c.align_lamp || 'gray')"></span>
              {{ lampText(c.align_lamp) }}
            </td>
            <td>{{ c.sweep_note || "—" }}</td>
            <td>
              <button class="mini-btn" :disabled="busyCar === c.car_no || c.align_lamp !== 'green'"
                      :title="c.align_lamp !== 'green' ? '未对齐的车不接收' : '接收装车'"
                      @click="receive(c)">
                {{ busyCar === c.car_no ? "接收中…" : "接收装车" }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
  `,
};
