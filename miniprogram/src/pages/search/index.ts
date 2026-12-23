import { query, request } from "../../lib/api";
import { begin, listData, loadList, loadNext, screenMethods, statusData } from "../../lib/screen";
import { ArticleCard, List, Tap, Topic } from "../../lib/types";
import { Card, card } from "../../lib/view";

const timers = new WeakMap<object, ReturnType<typeof setTimeout>>();
const path = (q: string) => "/reader/articles?" + query({ q });

Component({
  data: { ...statusData, ...listData, q: "", submitted: "", names: [] as string[] },
  methods: {
    ...screenMethods,
    async onLoad() {
      try {
        const { items } = await request<List<Topic>>("/reader/topics");
        const names = items
          .filter((t) => ["org", "product"].includes(t.facet) && t.name.length < 16)
          .sort((a, b) => b.count - a.count)
          .map((t) => t.name);
        this.setData({ names: [...new Set(names)].slice(0, 8) });
      } catch {
        // 快捷词读取失败时仍可直接输入。
      }
    },
    onUnload() {
      clearTimeout(timers.get(this));
    },
    input(e: WechatMiniprogram.Input) {
      this.setData({ q: e.detail.value });
      clearTimeout(timers.get(this));
      timers.set(this, setTimeout(() => void this.submit(), 400));
    },
    async submit() {
      clearTimeout(timers.get(this));
      const submitted = this.data.q.trim();
      if (submitted === this.data.submitted) return;
      this.setData({ submitted });
      await this.refresh();
    },
    async pick(e: Tap) {
      this.setData({ q: e.currentTarget.dataset.name });
      await this.submit();
    },
    async refresh() {
      const { submitted } = this.data;
      if (submitted) {
        await loadList<ArticleCard, Card>(this, path(submitted), card);
        return;
      }
      begin(this, "", listData);
      this.setData({ loading: false });
    },
    async loadMore() {
      if (this.data.submitted) await loadNext<ArticleCard, Card>(this, path(this.data.submitted), card);
    },
    onReachBottom() {
      void this.loadMore();
    },
  },
});
