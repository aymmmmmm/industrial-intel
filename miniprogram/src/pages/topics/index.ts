import { refreshList, request, query, hasSession } from "../../lib/api";
import { Article, Topic, List, Tap } from "../../lib/types";
import {
  statusData,
  beginRefresh,
  completeRefresh,
  scrollMethods,
  checkLogin,
  failure,
  actionFailure,
  facets,
  card,
  openTopic,
} from "../../lib/view";
let sequence = 0;
Component({
  data: {
    ...statusData,
    facets,
    facet: "field",
    q: "",
    searchQuery: "",
    topics: [] as Topic[],
    items: [] as Article[],
    total: 0,
    pageLoading: false,
    followingId: "",
  },
  methods: {
    ...scrollMethods,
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
    input(e: WechatMiniprogram.Input) {
      this.setData({ q: e.detail.value });
    },
    async clear() {
      this.setData({ q: "" });
      await this.refresh();
    },
    async changeFacet(e: Tap) {
      if (
        this.data.facet === e.currentTarget.dataset.id &&
        !this.data.searchQuery &&
        !this.data.q
      )
        return;
      this.setData({ facet: e.currentTarget.dataset.id, q: "" });
      await this.refresh();
    },
    async refresh() {
      const id = ++sequence;
      this.setData({ searchQuery: this.data.q.trim() });
      beginRefresh(this);

      this.setData({ loading: true, error: "", authRequired: false });
      try {
        if (this.data.searchQuery.trim()) {
          const r = await refreshList<Article>(
            "/reader/articles?" + query({ q: this.data.searchQuery }),
            this.data.items.length,
          );
          if (id !== sequence) return;
          this.setData({
            items: r.items.map(card),
            total: r.total,
            topics: [],
            loading: false,
          });
        } else {
          const r = await request<List<Topic>>(
            "/reader/topics?" + query({ facet: this.data.facet }),
          );
          if (id !== sequence) return;
          this.setData({
            topics: r.items,
            items: [],
            total: r.total,
            loading: false,
          });
        }
        completeRefresh(this);
      } catch (e) {
        if (id === sequence) {
          failure(this, e);
        }
      }
    },
    async loadMore() {
      if (
        !this.data.searchQuery.trim() ||
        this.data.pageLoading ||
        this.data.items.length >= this.data.total
      )
        return;
      const id = sequence;
      this.setData({ pageLoading: true });
      try {
        const r = await request<List<Article>>(
          "/reader/articles?" +
            query({
              q: this.data.searchQuery,
              offset: this.data.items.length,
              limit: 20,
            }),
        );
        if (id === sequence)
          this.setData({
            items: [...this.data.items, ...r.items.map(card)],
            total: r.total,
          });
      } catch (e) {
        if (id === sequence) failure(this, e);
      } finally {
        this.setData({ pageLoading: false });
      }
    },
    onReachBottom() {
      void this.loadMore();
    },
    openTopic,
    async follow(e: Tap) {
      const t = this.data.topics.find(
        (t) => t.id === e.currentTarget.dataset.id,
      );
      if (!t || this.data.followingId) return;
      if (!hasSession()) {
        wx.navigateTo({ url: "/pages/login/index" });
        return;
      }
      if (!checkLogin(this)) return;
      this.setData({ followingId: t.id });
      try {
        const updated = await request<Topic>(
          "/reader/topics/" + encodeURIComponent(t.id) + "/follow",
          "PUT",
          { followed: !t.followed },
        );
        this.setData({
          topics: this.data.topics.map((topic) =>
            topic.id === t.id ? updated : topic,
          ),
        });
        wx.showToast({
          title: updated.followed ? "已关注" : "已取消关注",
          icon: "none",
        });
      } catch (e) {
        actionFailure(this, e);
      } finally {
        this.setData({ followingId: "" });
      }
    },
  },
});
