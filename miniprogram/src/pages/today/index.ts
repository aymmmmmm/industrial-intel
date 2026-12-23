import { request } from "../../lib/api";
import { listData, loadList, loadNext, screenMethods, statusData } from "../../lib/screen";
import { ArticleCard, List, Overview, ReportCard } from "../../lib/types";
import { Card, Weekly, beijingDay, card, dayText, groupByDay, weekday, weekly } from "../../lib/view";

const PATH = "/reader/articles";
const blank = { weeklies: [] as Weekly[], nextAt: "" };

Component({
  data: {
    ...statusData,
    ...listData,
    ...blank,
    today: "",
    title: "",
    todayCount: 0,
    groups: [] as ReturnType<typeof groupByDay>,
  },
  observers: {
    "items, weeklies, today"(items: Card[], weeklies: Weekly[], today: string) {
      this.setData({
        groups: groupByDay(items, weeklies, today),
        todayCount: items.filter((item) => item.publishedDay === today).length,
      });
    },
  },
  methods: {
    ...screenMethods,
    async onShow() {
      // 跨过零点后重新读取，避免把昨天的文章当成今天的。
      await this.showCached(!!this.data.today && this.data.today !== beijingDay());
    },
    async refresh() {
      const today = beijingDay();
      this.setData({ today, title: `${dayText(today)} ${weekday(today)}` });
      await loadList<ArticleCard, Card>(this, PATH, card, {
        blank,
        // 周报和下期时间读取失败时，文章仍可阅读。
        load: async (current) => {
          const [weeklies, overview] = await Promise.all([
            request<List<ReportCard>>("/digests?kind=weekly&compact=true&limit=10").catch(() => null),
            request<Overview>("/reader/overview").catch(() => null),
          ]);
          if (!current()) return;
          if (weeklies) this.setData({ weeklies: weeklies.items.map(weekly) });
          if (overview) this.setData({ nextAt: overview.next_daily_at || "" });
        },
      });
    },
    async loadMore() {
      await loadNext<ArticleCard, Card>(this, PATH, card);
    },
    onReachBottom() {
      void this.loadMore();
    },
  },
});
