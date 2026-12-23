import { ApiError, hasSession, query, request } from "../../lib/api";
import { begin, failure, finish, screenMethods, signedIn, statusData } from "../../lib/screen";
import { Article, Evidence, ImageReference, Report, Tap } from "../../lib/types";
import { ArticleView, EvidenceView, article, copyText, evidence, toast } from "../../lib/view";

const blank = {
  value: null as ArticleView | null,
  source: null as EvidenceView | null,
  figure: null as ImageReference | null,
};
/** 原文摘录较长，点开出处时才放进页面数据。 */
const sources = new WeakMap<object, Evidence[]>();
const needsLogin = (error: unknown) => error instanceof ApiError && [401, 403, 428].includes(error.status);

Component({
  data: { ...statusData, ...blank, id: "", reportId: "", saving: false },
  methods: {
    ...screenMethods,
    onLoad(q: Record<string, string>) {
      this.setData({ id: q.id || "", reportId: q.report || "" });
    },
    async refresh() {
      const { id, reportId } = this.data;
      const run = begin(this, id + "|" + reportId, blank);
      const path = "/reader/articles/" + encodeURIComponent(id);
      try {
        let value = await request<Article>(path);
        if (reportId) {
          // 从日报或周报打开时，显示当期收录的版本。
          const report = await request<Report>("/digests/" + encodeURIComponent(reportId));
          const frozen = report.sources.find((a) => a.id === id);
          if (!frozen) throw new Error("本期汇总未引用这篇文章");
          value = { ...frozen, favorite: value.favorite, read_at: value.read_at };
        }
        if (!run.current()) return;
        sources.set(this, value.sources);
        finish(this, { value: article(value), source: null, figure: null });
      } catch (error) {
        run.fail(error);
        return;
      }
      if (!hasSession()) return;
      try {
        await request(path + "/state", "PUT", { read: true });
      } catch (error) {
        if (!needsLogin(error)) toast("阅读记录保存失败");
      }
    },
    async favorite() {
      const { value, saving, id } = this.data;
      if (!value || saving || !signedIn()) return;
      this.setData({ saving: true });
      try {
        const { favorite } = await request<{ favorite: boolean }>(
          "/reader/articles/" + encodeURIComponent(id) + "/state",
          "PUT",
          { favorite: !value.favorite },
        );
        this.setData({ "value.favorite": favorite });
        toast(favorite ? "已收藏" : "已取消收藏");
      } catch (error) {
        if (needsLogin(error) || (error instanceof ApiError && error.status === 404)) failure(this, error);
        else toast(error instanceof Error ? error.message : "收藏保存失败");
      } finally {
        this.setData({ saving: false });
      }
    },
    copyLink() {
      const all = sources.get(this) || [];
      const links = all.filter((s, i) => all.findIndex((x) => x.url === s.url) === i);
      const copy = (url: string) => copyText(url, "原文链接已复制");
      if (links.length === 1) copy(links[0].url);
      else if (links.length)
        wx.showActionSheet({
          itemList: links.slice(0, 6).map((s) => s.source_title),
          success: ({ tapIndex }) => copy(links[tapIndex].url),
        });
    },
    showSource(e: WechatMiniprogram.CustomEvent<{ id: string; no: number }>) {
      const found = sources.get(this)?.find((s) => s.id === e.detail.id);
      this.setData({ source: found ? evidence(found, e.detail.no) : null });
    },
    showFigure(e: Tap) {
      this.setData({ figure: this.data.value?.figures[e.currentTarget.dataset.index] || null });
    },
    closeSheet() {
      this.setData({ source: null, figure: null });
    },
    onShareAppMessage() {
      const { id, reportId, value } = this.data;
      return {
        title: value?.title || "工业情报",
        path: "/pages/article/index?" + query({ id, report: reportId }),
      };
    },
  },
});
