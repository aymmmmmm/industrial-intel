import { hasSession } from "../../lib/api";
import { noticeData, noticeMethods } from "../../lib/notice";
import { login, statusData } from "../../lib/screen";
import { Tap } from "../../lib/types";
import { beijingDay, dayText, timeText } from "../../lib/view";

Component({
  properties: { nextAt: String },
  data: { ...statusData, ...noticeData, when: "" },
  observers: {
    nextAt(value: string) {
      const coming = !!value && Date.parse(value) > Date.now();
      this.setData({ when: coming ? `${dayText(beijingDay(value))} ${timeText(value)}` : "" });
    },
  },
  lifetimes: {
    attached() {
      void this.load();
    },
  },
  pageLifetimes: {
    show() {
      void this.load();
    },
  },
  methods: {
    ...noticeMethods,
    async load() {
      try {
        await this.loadNotice();
        await this.retryPending();
      } catch {
        if (!hasSession()) this.setData({ ...noticeData });
        // 订阅状态读取失败不影响阅读；点击订阅会打开推送页并显示原因。
      }
    },
    async tap(e: Tap) {
      if (!hasSession()) login();
      else if (this.data.channel?.bound && this.data.channel.templates.daily) await this.subscribe(e);
      else wx.navigateTo({ url: "/pages/notice/index" });
    },
  },
});
