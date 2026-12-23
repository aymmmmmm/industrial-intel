import { query } from "../../lib/api";
import { checkLogin, listData, loadList, loadNext, screenMethods, statusData } from "../../lib/screen";
import { ArticleCard, ReportCard } from "../../lib/types";
import { Card, Weekly, card, directions, weekly } from "../../lib/view";

interface Source {
  title: string;
  path: string;
  empty: string;
  personal?: boolean;
}
const sources: Record<string, Source> = {
  favorites: { title: "收藏", path: "/reader/articles?collection=favorites", empty: "还没有收藏文章", personal: true },
  history: { title: "阅读记录", path: "/reader/articles?collection=history", empty: "还没有阅读记录", personal: true },
  weekly: { title: "周报", path: "/digests?kind=weekly&compact=true", empty: "还没有发布周报" },
};
// 阅读记录里全是读过的文章，不再用浅色区分。
const unmarked = (a: ArticleCard) => ({ ...card(a), read: false });

/** 方向、收藏、阅读记录和周报共用的列表页。 */
Component({
  data: { ...statusData, ...listData, kind: "", source: null as Source | null },
  methods: {
    ...screenMethods,
    onLoad(q: Record<string, string>) {
      const direction = directions.find((d) => d.id === q.id) || directions[0];
      const kind = sources[q.kind] ? q.kind : "direction";
      const source = sources[kind] || {
        title: direction.name,
        path: "/reader/articles?" + query({ direction: direction.id }),
        empty: "这个方向还没有文章",
      };
      this.setData({ kind, source });
      wx.setNavigationBarTitle({ title: source.title });
    },
    async refresh() {
      const { kind, source } = this.data;
      if (!source || (source.personal && !checkLogin(this, listData))) return;
      if (kind === "weekly") await loadList<ReportCard, Weekly>(this, source.path, weekly);
      else await loadList<ArticleCard, Card>(this, source.path, kind === "history" ? unmarked : card);
    },
    async loadMore() {
      const { kind, source } = this.data;
      if (!source) return;
      if (kind === "weekly") await loadNext<ReportCard, Weekly>(this, source.path, weekly);
      else await loadNext<ArticleCard, Card>(this, source.path, kind === "history" ? unmarked : card);
    },
    onReachBottom() {
      void this.loadMore();
    },
  },
});
