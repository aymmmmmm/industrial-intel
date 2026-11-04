import { refreshList, request, query } from "../../lib/api";
import {
  Article,
  List,
  Topic,
  Member,
  Preferences,
  Tap,
} from "../../lib/types";
import {
  statusData,
  beginRefresh,
  completeRefresh,
  scrollMethods,
  checkLogin,
  failure,
  actionFailure,
  card,
  openTopic,
} from "../../lib/view";
type Channel = {
  configured: boolean;
  sending_enabled: boolean;
  bound: boolean;
  templates: Record<string, string>;
  grants: Record<string, number>;
  message: string;
};
type Subscription = { id: string; template_id: string };
const names: Record<string, string> = {
  favorites: "我的收藏",
  history: "阅读记录",
  follows: "关注的专题",
  notifications: "通知与订阅",
  account: "账号",
};
Component({
  data: {
    ...statusData,
    kind: "favorites",
    title: "我的收藏",
    items: [] as Article[],
    topics: [] as Topic[],
    total: 0,
    pageLoading: false,
    prefs: null as Preferences | null,
    member: null as Member | null,
    saving: false,
    followingId: "",
    channel: null as Channel | null,
    subscriptions: {} as Record<string, Subscription>,
  },
  methods: {
    ...scrollMethods,
    onLoad(q: Record<string, string>) {
      const kind = names[q.kind] ? q.kind : "favorites";
      this.setData({ kind, title: names[kind] });
      wx.setNavigationBarTitle({ title: names[kind] });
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
      if (!checkLogin(this)) {
        this.setData({ items: [], topics: [], prefs: null, member: null });
        return;
      }
      this.setData({ loading: true, error: "", authRequired: false });
      try {
        const kind = this.data.kind;
        if (kind === "favorites" || kind === "history") {
          const r = await refreshList<Article>(
            "/reader/articles?" + query({ collection: kind }),
            this.data.items.length,
          );
          this.setData({ items: r.items.map(card), total: r.total });
        } else if (kind === "follows") {
          const r = await request<List<Topic>>("/reader/topics?followed=true");
          this.setData({ topics: r.items });
        } else if (kind === "notifications") {
          this.setData({
            prefs: await request<Preferences>("/reader/preferences"),
          });
          await this.loadChannel();
        } else {
          const r = await request<{ member: Member }>("/auth/session");
          this.setData({ member: r.member });
        }
        this.setData({ loading: false });
        completeRefresh(this);
      } catch (e) {
        failure(this, e);
      }
    },
    async loadChannel() {
      const channel = await request<Channel>("/reader/notifications");
      const subscriptions: Record<string, Subscription> = {};
      if (channel.configured && channel.bound) {
        for (const kind of Object.keys(channel.templates))
          subscriptions[kind] = await request<Subscription>(
            "/reader/notifications/prepare",
            "POST",
            { kind },
          );
      }
      this.setData({ channel, subscriptions });
    },
    async bindWechat() {
      if (this.data.saving) return;
      this.setData({ saving: true });
      try {
        const login =
          await new Promise<WechatMiniprogram.LoginSuccessCallbackResult>(
            (resolve, reject) => wx.login({ success: resolve, fail: reject }),
          );
        await request("/reader/notifications/bind", "POST", {
          code: login.code,
        });
        await this.loadChannel();
      } catch (e) {
        failure(this, e);
      } finally {
        this.setData({ saving: false });
      }
    },
    subscribe(e: Tap) {
      const kind = e.currentTarget.dataset.kind;
      const pending = this.data.subscriptions[kind];
      if (!pending || this.data.saving) return;
      this.setData({ saving: true });
      wx.requestSubscribeMessage({
        tmplIds: [pending.template_id],
        success: async (result) => {
          try {
            const value = result[pending.template_id];
            if (["accept", "reject", "ban", "filter"].includes(value)) {
              await request(
                `/reader/notifications/grants/${pending.id}`,
                "POST",
                { result: value },
              );
              wx.showToast({
                title: value === "accept" ? "已授权一次通知" : "未授权通知",
                icon: "none",
              });
            }
            await this.loadChannel();
          } catch (error) {
            failure(this, error);
          } finally {
            this.setData({ saving: false });
          }
        },
        fail: () => {
          this.setData({ saving: false });
          wx.showToast({ title: "订阅未完成，请重试", icon: "none" });
        },
      });
    },
    async loadMore() {
      if (this.data.pageLoading || this.data.items.length >= this.data.total)
        return;
      this.setData({ pageLoading: true });
      try {
        const r = await request<List<Article>>(
          "/reader/articles?" +
            query({
              collection: this.data.kind,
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
    async follow(e: Tap) {
      const id = e.currentTarget.dataset.id;
      if (
        this.data.followingId ||
        !this.data.topics.some((topic) => topic.id === id)
      )
        return;
      this.setData({ followingId: id });
      try {
        await request(
          "/reader/topics/" + encodeURIComponent(id) + "/follow",
          "PUT",
          { followed: false },
        );
        const topics = this.data.topics.filter((topic) => topic.id !== id);
        this.setData({ topics, total: topics.length });
        wx.showToast({ title: "已取消关注", icon: "none" });
      } catch (e) {
        actionFailure(this, e);
      } finally {
        this.setData({ followingId: "" });
      }
    },
    async preference(e: WechatMiniprogram.SwitchChange) {
      if (!this.data.prefs || this.data.saving) return;
      this.setData({ saving: true });
      const { daily, major, weekly } = this.data.prefs;
      try {
        const prefs = await request<Preferences>("/reader/preferences", "PUT", {
          daily,
          major,
          weekly,
          [e.currentTarget.dataset.key]: e.detail.value,
        });
        this.setData({ prefs });
      } catch (e) {
        failure(this, e);
      } finally {
        this.setData({ saving: false });
      }
    },
    changePassword() {
      wx.navigateTo({ url: "/pages/password/index" });
    },
    openTopic,
  },
});
