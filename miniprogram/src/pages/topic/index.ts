import { refreshList, request, query, hasSession } from "../../lib/api";
import { Topic, Article, List } from "../../lib/types";
import {
  statusData,
  beginRefresh,
  completeRefresh,
  scrollMethods,
  checkLogin,
  failure,
  actionFailure,
  card,
} from "../../lib/view";
Component({
  data: {
    ...statusData,
    id: "",
    topic: null as Topic | null,
    items: [] as Article[],
    total: 0,
    pageLoading: false,
    following: false,
  },
  methods: {
    ...scrollMethods,
    onLoad(q: Record<string, string>) {
      let id = "";
      try {
        id = decodeURIComponent(q.id || "");
      } catch {
        // Invalid shared links must not crash page initialization.
      }
      this.setData({ id });
    },
    async onShow() {
      await this.showCached();
    },
    async onPullDownRefresh() {
      try {
        await this.showCached(true);
      } finally {
        wx.stopPullDownRefresh();
      }
    },
    async refresh() {
      beginRefresh(this);

      if (!this.data.id) {
        this.setData({ error: "专题链接无效", items: [], topic: null });
        return;
      }
      this.setData({ loading: true, error: "", authRequired: false });
      try {
        const [topic, r] = await Promise.all([
          request<Topic>("/reader/topics/" + encodeURIComponent(this.data.id)),
          refreshList<Article>(
            "/reader/articles?" + query({ topic_id: this.data.id }),
            this.data.items.length,
          ),
        ]);
        this.setData({
          topic,
          items: r.items.map(card),
          total: r.total,
          loading: false,
        });
        completeRefresh(this);
      } catch (e) {
        failure(this, e);
      }
    },
    async follow() {
      if (!this.data.topic || this.data.following) return;
      if (!hasSession()) {
        wx.navigateTo({ url: "/pages/login/index" });
        return;
      }
      if (!checkLogin(this)) return;
      this.setData({ following: true });
      try {
        const topic = await request<Topic>(
          "/reader/topics/" + encodeURIComponent(this.data.id) + "/follow",
          "PUT",
          { followed: !this.data.topic.followed },
        );
        this.setData({ topic });
        wx.showToast({
          title: topic.followed ? "已关注" : "已取消关注",
          icon: "none",
        });
      } catch (e) {
        actionFailure(this, e);
      } finally {
        this.setData({ following: false });
      }
    },
    async loadMore() {
      if (this.data.pageLoading || this.data.items.length >= this.data.total)
        return;
      this.setData({ pageLoading: true });
      try {
        const r = await request<List<Article>>(
          "/reader/articles?" +
            query({
              topic_id: this.data.id,
              offset: this.data.items.length,
              limit: 20,
            }),
        );
        this.setData({
          items: [...this.data.items, ...r.items.map(card)],
          total: r.total,
        });
      } catch (e) {
        failure(this, e);
      } finally {
        this.setData({ pageLoading: false });
      }
    },
    onReachBottom() {
      void this.loadMore();
    },
  },
});
