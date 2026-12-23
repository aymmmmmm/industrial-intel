import { noticeData, noticeMethods } from "../../lib/notice";
import { begin, checkLogin, finish, screenMethods, statusData } from "../../lib/screen";
import { Channel, NoticeKind, Preferences } from "../../lib/types";

const kinds: Array<{ kind: NoticeKind; name: string; when: string }> = [
  { kind: "daily", name: "日报", when: "工作日 08:30，有新文章时推送" },
  { kind: "weekly", name: "周报", when: "周五 17:00 后推送" },
  { kind: "major", name: "重要文章", when: "发布后推送" },
];

Component({
  data: {
    ...statusData,
    ...noticeData,
    rows: [] as Array<{ kind: NoticeKind; name: string; note: string; button: string; light: boolean; on: boolean }>,
  },
  observers: {
    "channel, prefs, pending"(channel: Channel | null, prefs: Preferences | null, pending: Record<string, boolean>) {
      if (!channel || !prefs) {
        this.setData({ rows: [] });
        return;
      }
      this.setData({
        rows: kinds.map(({ kind, name, when }) => {
          const left = channel.grants?.[kind] || 0;
          const off = !!left && !prefs[kind];
          let note = left ? `${off ? "已关闭，" : ""}剩余 ${left} 次` : when;
          let button = off ? "开启" : left ? "再订一次" : "订阅";
          if (!channel.templates[kind]) [note, button] = ["暂未开通", ""];
          else if (pending[kind]) [note, button] = ["微信已允许，授权尚未保存", "重试"];
          else if (!channel.grants) note = "剩余次数暂未更新";
          return { kind, name, note, button, light: !!left && !pending[kind], on: !!left && !off && !pending[kind] };
        }),
      });
    },
  },
  methods: {
    ...screenMethods,
    ...noticeMethods,
    async refresh() {
      if (!checkLogin(this, noticeData)) return;
      const run = begin(this, "", noticeData);
      try {
        await this.loadNotice();
        if (run.current()) finish(this, {});
      } catch (error) {
        run.fail(error);
      }
    },
    async showCached(force = false) {
      await screenMethods.showCached.call(this, force);
      if (this.data.hasContent) await this.retryPending();
    },
  },
});
