/** 微信订阅：授权、补传和接收开关，由今日页的订阅入口和推送页共用。 */
import { ApiError, hasSession, memberId, request, sessionStamp } from "./api";
import { Screen, actionFailure } from "./screen";
import { bindWechat } from "./session";
import {
  SubscriptionReceipt,
  finishSubscription,
  lockSubscription,
  pendingSubscriptions,
  persistSubscriptions,
  rememberSubscription,
} from "./subscription-receipts";
import { Channel, NoticeKind, Preferences, Tap } from "./types";
import { toast } from "./view";

export const noticeData = {
  channel: null as Channel | null,
  prefs: null as Preferences | null,
  /** 微信已允许、服务器尚未确认的类别。 */
  pending: {} as Partial<Record<NoticeKind, boolean>>,
  noticeSession: -1,
  saving: false,
};
interface NoticeScreen extends Screen {
  data: Screen["data"] & typeof noticeData;
  loadNotice(): Promise<void>;
  updatePending(): SubscriptionReceipt[];
  confirmReceipt(member: string, stamp: number, receipt: SubscriptionReceipt, interactive: boolean): Promise<void>;
  savePreference(kind: NoticeKind, on: boolean): Promise<void>;
}
const switchedAccount = "微信已允许，请回到原账号保存本次授权";
const declined: Record<string, string> = {
  reject: "你未允许本次订阅",
  ban: "微信不允许订阅这类通知，请检查订阅设置",
  filter: "微信未提供这个通知模板，请联系管理员",
};
function subscribeError(code: number) {
  if (code === 20004) return "微信的订阅消息总开关已关闭，请在小程序设置中开启";
  if (code === 10002 || code === 10003) return "微信订阅请求失败，请检查网络后重试";
  if (code === 10004 || code === 20001) return "微信订阅模板不可用，请联系管理员";
  return "微信订阅未完成，请重试";
}
function askWechat(templateId: string) {
  return new Promise<string>((resolve, reject) => {
    if (typeof wx.requestSubscribeMessage !== "function") {
      reject(new Error("当前微信版本不支持订阅通知，请更新微信"));
      return;
    }
    wx.requestSubscribeMessage({
      tmplIds: [templateId],
      success: (result) => resolve(result[templateId]),
      fail: (error) => reject(new Error(subscribeError(error.errCode))),
    });
  });
}
const loginLost = (error: unknown) => error instanceof ApiError && [401, 403, 428].includes(error.status);
/** 会话被服务器判为失效，而不是换了账号。 */
const signedOut = (error: unknown) => loginLost(error) && !hasSession();

export const noticeMethods = {
  async loadNotice(this: NoticeScreen) {
    if (!hasSession()) {
      this.setData({ ...noticeData });
      return;
    }
    const stamp = sessionStamp();
    const [channel, prefs] = await Promise.all([
      request<Channel>("/reader/notifications"),
      request<Preferences>("/reader/preferences"),
    ]);
    if (stamp !== sessionStamp()) return;
    this.setData({ channel, prefs, noticeSession: stamp });
    this.updatePending();
  },
  updatePending(this: NoticeScreen) {
    const { channel, noticeSession } = this.data;
    if (noticeSession !== sessionStamp()) return [];
    const receipts = channel?.configured && channel.bound
      ? pendingSubscriptions(memberId(), channel.templates as Record<string, string>)
      : [];
    this.setData({ pending: Object.fromEntries(receipts.map(({ kind }) => [kind, true])) });
    return receipts;
  },
  /** 补传上次没有保存成功的授权。 */
  async retryPending(this: NoticeScreen) {
    const { saving, noticeSession } = this.data;
    if (saving) return;
    const receipts = this.updatePending();
    if (!receipts.length) return;
    const member = memberId();
    this.setData({ saving: true });
    try {
      for (const receipt of receipts) {
        if (noticeSession !== sessionStamp()) break;
        const release = lockSubscription(member, receipt.kind, receipt.templateId);
        if (!release) continue;
        try {
          await this.confirmReceipt(member, noticeSession, receipt, false);
        } finally {
          release();
        }
      }
    } finally {
      this.setData({ saving: false });
    }
  },
  /** 微信只允许在点击后直接弹出授权窗口，所以弹窗之前不能等待任何请求。 */
  async subscribe(this: NoticeScreen, e: Tap) {
    const kind = e.currentTarget.dataset.kind as NoticeKind;
    const { channel, prefs, saving, noticeSession: stamp, pending } = this.data;
    const templateId = channel?.templates[kind];
    if (!channel?.bound || !channel.configured || !templateId || saving || stamp !== sessionStamp()) return;
    const member = memberId();
    const release = lockSubscription(member, kind, templateId);
    if (!release) return;
    this.setData({ saving: true });
    try {
      let [receipt] = pendingSubscriptions(member, { [kind]: templateId });
      if (!receipt) {
        if (pending[kind]) {
          this.updatePending();
          return;
        }
        if (channel.grants?.[kind] && prefs && !prefs[kind]) {
          await this.savePreference(kind, true);
          toast("已开启推送");
          return;
        }
        const answer = await askWechat(templateId);
        if (answer !== "accept") {
          if (stamp === sessionStamp()) toast(declined[answer] || "微信未返回授权结果，请重试");
          return;
        }
        receipt = rememberSubscription(member, kind, templateId);
      }
      if (stamp !== sessionStamp()) {
        toast(switchedAccount);
        return;
      }
      this.updatePending();
      await this.confirmReceipt(member, stamp, receipt, true);
    } catch (error) {
      if (stamp === sessionStamp() || signedOut(error)) actionFailure(this, error);
    } finally {
      release();
      this.setData({ saving: false });
    }
  },
  async confirmReceipt(
    this: NoticeScreen, member: string, stamp: number, receipt: SubscriptionReceipt, interactive: boolean,
  ) {
    persistSubscriptions(member);
    const kind = receipt.kind as NoticeKind;
    try {
      const { id, status } = await request<{ id: string; status: string }>("/reader/notifications/confirm", "POST", {
        kind,
        template_id: receipt.templateId,
        receipt_id: receipt.receiptId,
        ...(receipt.legacyGrantId ? { legacy_grant_id: receipt.legacyGrantId } : {}),
      });
      const confirmed = ["accepted", "reserved", "consumed"].includes(status);
      if (!id || (!confirmed && status !== "rejected")) throw new Error("服务器未返回有效的授权确认");
      finishSubscription(member, receipt);
      if (stamp !== sessionStamp()) return;
      this.updatePending();
      if (confirmed) {
        this.setData({ "channel.grants": null });
        try {
          // 订阅即表示要接收，同时打开这一类的接收开关。
          if (this.data.prefs && !this.data.prefs[kind]) await this.savePreference(kind, true);
          await this.loadNotice();
        } catch (error) {
          if (stamp !== sessionStamp() || loginLost(error)) throw error;
          toast(this.data.prefs?.[kind] ? "授权已保存，剩余次数暂未更新" : "授权已保存，推送未开启，请重试");
          return;
        }
      }
      if (stamp !== sessionStamp() || (!interactive && confirmed)) return;
      toast(
        status === "accepted" ? "已订阅一次" : confirmed ? "本次授权已用于通知" : "本次授权未保存，请重新订阅",
      );
    } catch (error) {
      if (signedOut(error) || (stamp === sessionStamp() && loginLost(error))) {
        actionFailure(this, error);
      } else if (stamp !== sessionStamp()) {
        if (interactive) toast(switchedAccount);
      } else if (interactive) {
        const reason = error instanceof ApiError && error.status === 0 ? error.message : "请重试保存";
        toast(`微信已允许，保存授权失败：${reason}`);
      }
    }
  },
  async savePreference(this: NoticeScreen, kind: NoticeKind, on: boolean) {
    const { daily, weekly, major } = this.data.prefs!;
    this.setData({
      prefs: await request<Preferences>("/reader/preferences", "PUT", { daily, weekly, major, [kind]: on }),
    });
  },
  async closeNotice(this: NoticeScreen, e: Tap) {
    if (!this.data.prefs || this.data.saving) return;
    this.setData({ saving: true });
    try {
      await this.savePreference(e.currentTarget.dataset.kind, false);
      toast("已关闭推送");
    } catch (error) {
      actionFailure(this, error);
    } finally {
      this.setData({ saving: false });
    }
  },
  async bind(this: NoticeScreen) {
    if (this.data.saving) return;
    this.setData({ saving: true });
    try {
      await bindWechat();
      await this.loadNotice();
      toast("已绑定微信");
    } catch (error) {
      actionFailure(this, error);
    } finally {
      this.setData({ saving: false });
    }
  },
};
