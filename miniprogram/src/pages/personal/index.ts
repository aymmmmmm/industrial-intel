import {
  ApiError,
  refreshList,
  request,
  query,
  sessionStamp,
} from "../../lib/api";
import {
  Article,
  List,
  Topic,
  Member,
  Preferences,
  Tap,
} from "../../lib/types";
import {
  SubscriptionReceipt,
  finishSubscription,
  lockSubscription,
  pendingSubscriptions,
  persistSubscriptions,
  rememberSubscription,
} from "../../lib/subscription-receipts";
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
  grants: Record<string, number> | null;
  message: string;
};
const sessionChangedNotice = "微信已允许，请回到原账号保存本次授权";
const confirmPath = "/reader/notifications/confirm";
const subscriptionDeclines: Record<string, string> = {
  reject: "你未允许本次订阅",
  ban: "微信不允许订阅这类通知，请检查订阅设置",
  filter: "微信未提供这个通知模板，请联系管理员",
};
function subscriptionError(
  error: WechatMiniprogram.RequestSubscribeMessageFailCallbackResult,
) {
  switch (error.errCode) {
    case 20004:
      return "微信的订阅消息总开关已关闭，请在小程序设置中开启";
    case 10002:
    case 10003:
      return "微信订阅请求失败，请检查网络后重试";
    case 10004:
    case 20001:
      return "微信订阅模板不可用，请联系管理员";
    default:
      return "微信订阅未完成，请重试";
  }
}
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
    channelMemberId: "",
    channelSession: -1,
    acceptedSubscriptions: {} as Record<string, boolean>,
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
      await this.retrySubscriptions();
    },
    async onPullDownRefresh() {
      try {
        await this.showCached(true);
        await this.retrySubscriptions();
      } finally {
        wx.stopPullDownRefresh();
      }
    },
    async refresh() {
      beginRefresh(this);
      if (!checkLogin(this)) {
        this.setData({
          items: [],
          topics: [],
          prefs: null,
          member: null,
          channel: null,
          channelMemberId: "",
          channelSession: -1,
          acceptedSubscriptions: {},
        });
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
      const stamp = sessionStamp();
      const [channel, { member }] = await Promise.all([
        request<Channel>("/reader/notifications"),
        request<{ member: Member }>("/auth/session"),
      ]);
      if (stamp !== sessionStamp()) return;
      this.setData({
        channel,
        channelMemberId: member.id,
        channelSession: stamp,
      });
      this.updateSubscriptionState();
    },
    updateSubscriptionState() {
      const { channel, channelMemberId, channelSession } = this.data;
      if (channelSession !== sessionStamp()) return;
      const receipts = channel?.configured && channel.bound
        ? pendingSubscriptions(channelMemberId, channel.templates)
        : [];
      const acceptedSubscriptions = Object.fromEntries(receipts.map(({ kind }) => [kind, true]));
      this.setData({ acceptedSubscriptions });
      return receipts;
    },
    async retrySubscriptions() {
      if (this.data.kind !== "notifications" || this.data.saving || this.data.authRequired) return;
      const { channelMemberId, channelSession } = this.data;
      const receipts = this.updateSubscriptionState();
      if (!receipts?.length) return;
      this.setData({ saving: true });
      try {
        for (const receipt of receipts) {
          if (channelSession !== sessionStamp()) break;
          const release = lockSubscription(channelMemberId, receipt.kind, receipt.templateId);
          if (!release) continue;
          try {
            await this.confirmSubscription(channelMemberId, channelSession, receipt, false);
          } finally {
            release();
          }
        }
      } finally {
        this.setData({ saving: false });
      }
    },
    async bindWechat() {
      if (this.data.saving) return;
      this.setData({ saving: true });
      try {
        const login =
          await new Promise<WechatMiniprogram.LoginSuccessCallbackResult>(
            (resolve, reject) =>
              wx.login({
                success: resolve,
                fail: () => reject(new Error("微信登录未完成，绑定请求尚未提交")),
              }),
          );
        if (!login.code) throw new Error("微信未返回登录凭据，请重新绑定");
        await request("/reader/notifications/bind", "POST", {
          code: login.code,
        });
        await this.loadChannel();
      } catch (e) {
        actionFailure(this, e);
      } finally {
        this.setData({ saving: false });
      }
    },
    async subscribe(e: Tap) {
      const kind = e.currentTarget.dataset.kind;
      const { channel, channelMemberId, channelSession, saving } = this.data;
      const stamp = sessionStamp();
      const templateId = channel?.templates[kind];
      if (
        !channel?.bound ||
        !channel.configured ||
        !templateId ||
        !channelMemberId ||
        saving ||
        channelSession !== stamp
      ) {
        return;
      }
      const release = lockSubscription(channelMemberId, kind, templateId);
      if (!release) return;
      this.setData({ saving: true });
      try {
        let [receipt] = pendingSubscriptions(channelMemberId, { [kind]: templateId });
        if (!receipt) {
          if (this.data.acceptedSubscriptions[kind]) {
            this.updateSubscriptionState();
            return;
          }
          if (typeof wx.requestSubscribeMessage !== "function")
            throw new Error("当前微信版本不支持订阅通知，请更新微信");
          const result =
            await new Promise<WechatMiniprogram.RequestSubscribeMessageSuccessCallbackResult>(
              (resolve, reject) => wx.requestSubscribeMessage({
                tmplIds: [templateId],
                success: resolve,
                fail: (error) => reject(new Error(subscriptionError(error))),
              }),
            );
          const value = result[templateId];
          if (value !== "accept") {
            if (stamp !== sessionStamp()) return;
            wx.showToast({
              title: subscriptionDeclines[value] || "微信未返回授权结果，请重试",
              icon: "none",
            });
            return;
          }
          receipt = rememberSubscription(channelMemberId, kind, templateId);
        }
        if (stamp !== sessionStamp()) {
          wx.showToast({ title: sessionChangedNotice, icon: "none" });
          return;
        }
        this.updateSubscriptionState();
        await this.confirmSubscription(channelMemberId, stamp, receipt, true);
      } catch (error) {
        if (stamp === sessionStamp()) actionFailure(this, error);
      } finally {
        release();
        this.setData({ saving: false });
      }
    },
    async confirmSubscription(memberId: string, stamp: number, receipt: SubscriptionReceipt, interactive: boolean) {
      persistSubscriptions(memberId);
      try {
        const { id, status } = await request<{ id: string; status: string }>(confirmPath, "POST", {
          kind: receipt.kind,
          template_id: receipt.templateId,
          receipt_id: receipt.receiptId,
          ...(receipt.legacyGrantId ? { legacy_grant_id: receipt.legacyGrantId } : {}),
        });
        const confirmed = ["accepted", "reserved", "consumed"].includes(status);
        if (!id || (!confirmed && status !== "rejected"))
          throw new Error("服务器未返回有效的授权确认");
        finishSubscription(memberId, receipt);
        if (stamp !== sessionStamp()) return;
        this.updateSubscriptionState();
        if (confirmed) this.setData({ "channel.grants": null });
        try {
          await this.loadChannel();
        } catch (error) {
          if (
            !confirmed || stamp !== sessionStamp() ||
            (error instanceof ApiError && [401, 403, 428].includes(error.status))
          ) throw error;
          wx.showToast({ title: "授权已保存，剩余次数暂未更新，请刷新", icon: "none" });
          return;
        }
        if (stamp !== sessionStamp() || (!interactive && confirmed)) return;
        wx.showToast({
          title: status === "accepted"
            ? "已授权一次通知"
            : confirmed
              ? "本次授权已用于通知"
              : "本次授权未保存，请重新订阅",
          icon: "none",
        });
      } catch (error) {
        if (stamp !== sessionStamp()) {
          if (interactive) wx.showToast({ title: sessionChangedNotice, icon: "none" });
          return;
        }
        if (error instanceof ApiError && [401, 403, 428].includes(error.status)) {
          actionFailure(this, error);
          return;
        }
        const reason = error instanceof ApiError && error.status === 0 ? error.message : "请重试保存";
        if (interactive) wx.showToast({ title: `微信已允许，保存授权失败：${reason}`, icon: "none" });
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
