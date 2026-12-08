const LoginView = {
  props: ["api"],
  data() {
    return {
      username: "glaze01",
      password: "glaze01",
      err: "",
      seats: [
        { username: "glaze01", password: "glaze01", label: "淋釉甲班 glaze01" },
        { username: "scale01", password: "scale01", label: "司磅席 scale01（只改一边会被拒）" },
        { username: "kiln01", password: "kiln01", label: "窑操班长 kiln01" },
        { username: "view01", password: "view01", label: "只读质检 view01" },
      ],
    };
  },
  methods: {
    fill(s) {
      this.username = s.username;
      this.password = s.password;
      this.err = "";
    },
    async submit() {
      this.err = "";
      try {
        const r = await this.api("/api/login", {
          method: "POST",
          body: JSON.stringify({ username: this.username, password: this.password }),
        });
        this.$emit("logged-in", r);
      } catch (e) { this.err = String(e.message || e); }
    },
  },
  template: `
  <section class="login-card">
    <h2>施釉线席位登录</h2>
    <label>工号<input v-model="username" /></label>
    <label>口令<input v-model="password" type="password" @keyup.enter="submit" /></label>
    <button @click="submit">进入 MES</button>
    <p class="err" v-if="err">{{ err }}</p>
    <div class="seat-quick">
      <p class="f14-dim" style="margin:0.6rem 0 0.3rem">快捷席位：</p>
      <button type="button" class="seat-btn" v-for="s in seats" :key="s.username" @click="fill(s)">{{ s.label }}</button>
    </div>
  </section>
  `,
};
