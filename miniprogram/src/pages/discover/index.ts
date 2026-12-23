import { request } from "../../lib/api";
import { listData, loadList, loadNext, screenMethods, statusData } from "../../lib/screen";
import { ArticleCard, List, Overview, ReportCard } from "../../lib/types";
import { Card, Weekly, card, directions, openPage, weekly } from "../../lib/view";

const PATH = "/reader/articles";
const blank = { latestWeekly: null as Weekly | null, weeklyTotal: 0, counts: [] as number[] };

Component({
  data: { ...statusData, ...listData, ...blank, directions },
  methods: {
    ...screenMethods,
    async refresh() {
      await loadList<ArticleCard, Card>(this, PATH, card, {
        blank,
        load: async (current) => {
          const [weeklies, overview] = await Promise.all([
            request<List<ReportCard>>("/digests?kind=weekly&compact=true&limit=1").catch(() => null),
            request<Overview>("/reader/overview").catch(() => null),
          ]);
          if (!current()) return;
          if (weeklies)
            this.setData({
              latestWeekly: weeklies.items.length ? weekly(weeklies.items[0]) : null,
              weeklyTotal: weeklies.total,
            });
          if (overview)
            this.setData({
              counts: directions.map((d) => d.categories.reduce((sum, id) => sum + (overview.categories[id] || 0), 0)),
            });
        },
      });
    },
    async loadMore() {
      await loadNext<ArticleCard, Card>(this, PATH, card);
    },
    onReachBottom() {
      void this.loadMore();
    },
    openPage,
  },
});
