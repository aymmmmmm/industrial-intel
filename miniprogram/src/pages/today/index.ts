import {
  ApiError,
  CACHE_MS,
  cacheStamp,
  invalidateReads,
  hasSession,
  query,
  refreshList,
  request,
  sessionStamp,
} from "../../lib/api";
import {
  Article,
  List,
  Overview,
  ReportCard,
  Report,
  Tap,
} from "../../lib/types";
import {
  statusData,
  scrollMethods,
  failure,
  categories,
  card,
  dateLabel,
  period,
  openReport,
} from "../../lib/view";

type Section = "latest" | "daily" | "overview";
interface Refresh {
  at: number;
  stamp: string;
  session: number;
  category: string;
  day: string;
}
const refreshes = new WeakMap<object, Refresh>();
type RecentDaily = { id: string; day: string };
const MAX_ORIGINAL_AGE = 7 * 24 * 60 * 60 * 1000;

function beijingDay(at = Date.now()) {
  return dateLabel(new Date(at).toISOString());
}

function dateOnlyTime(value?: string | null) {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return NaN;
  const time = Date.parse(`${value}T00:00:00Z`);
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value
    ? time
    : NaN;
}

function withReaderState(items: Article[], overview: Overview | null) {
  return items.map((item) => ({
    ...item,
    ...overview?.article_states?.[item.id],
  }));
}

async function readDaily(day: string) {
  const reports = await request<List<ReportCard>>(
    "/digests?kind=daily&compact=true&limit=1",
  );
  const empty = {
    daily: null,
    dailyItems: [],
    recentDaily: null,
    dailyOutdated: false,
  };
  const latest = reports.items[0];
  if (!latest || beijingDay() !== day) return empty;
  const recentDaily = { id: latest.id, day: dateLabel(latest.window_end) };
  if (recentDaily.day !== day) return { ...empty, recentDaily };
  const full = await request<Report>(
    "/digests/" + encodeURIComponent(latest.id),
  );
  const sources = new Map(full.sources.map((article) => [article.id, article]));
  const cutoff = dateOnlyTime(day);
  const dailyOutdated = full.content.themes.some((theme) =>
    theme.article_ids.some((id) => {
      const age = cutoff - dateOnlyTime(sources.get(id)?.content.source_date);
      return !(age >= 0 && age <= MAX_ORIGINAL_AGE);
    }),
  );
  if (dailyOutdated) return { ...empty, recentDaily, dailyOutdated };
  const dailyItems = full.content.themes.flatMap((theme) =>
    theme.article_ids
      .map((id) => sources.get(id))
      .filter((article): article is Article => !!article)
      .map((article) =>
        card({
          ...article,
          content: {
            ...article.content,
            summary: {
              reading: theme.reading.lead,
              insight: theme.insight.lead,
            },
          },
        }),
      ),
  );
  return {
    ...empty,
    daily: {
      ...latest,
      period: period(latest.window_start, latest.window_end),
    },
    dailyItems,
  };
}

Component({
  data: {
    ...statusData,
    mode: "daily",
    signedIn: false,
    category: "",
    categories,
    items: [] as Article[],
    total: 0,
    overview: null as Overview | null,
    overviewError: "",
    daily: null as ReportCard | null,
    recentDaily: null as RecentDaily | null,
    dailyOutdated: false,
    dailyReady: false,
    dailyLoading: false,
    dailyError: "",
    today: beijingDay(),
    pageLoading: false,
    dailyItems: [] as Article[],
  },
  methods: {
    ...scrollMethods,
    async showCached(force = false) {
      const saved = refreshes.get(this);
      if (
        force ||
        !saved ||
        saved.day !== beijingDay() ||
        saved.stamp !== cacheStamp() ||
        saved.category !== this.data.category ||
        Date.now() - saved.at >= CACHE_MS ||
        this.data.authRequired ||
        (this.data.mode === "latest"
          ? this.data.error || this.data.overviewError
          : this.data.dailyError)
      ) {
        await this.refresh(force);
      }
      this.restoreScroll();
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
    sectionFailure(section: Section, error: unknown) {
      if (error instanceof ApiError && [401, 403, 428].includes(error.status)) {
        refreshes.delete(this);
        failure(this, error);
        this.setData({
          dailyReady: false,
          dailyLoading: false,
          dailyError: this.data.error,
          overviewError: "",
          recentDaily: null,
          dailyOutdated: false,
        });
        return;
      }
      const message =
        error instanceof Error ? error.message : "加载失败，请重试";
      const retain =
        error instanceof ApiError &&
        (error.status === 0 || error.status >= 500);
      if (section === "latest") {
        this.setData({
          loading: false,
          error: message,
          ...(retain ? {} : { items: [], total: 0, hasContent: false }),
        });
      } else if (section === "daily") {
        this.setData({
          dailyLoading: false,
          dailyError: message,
          ...(retain ? {} : {
            daily: null, dailyItems: [], dailyReady: false,
            recentDaily: null, dailyOutdated: false,
          }),
        });
      } else {
        this.setData({
          overviewError: message,
          ...(retain ? {} : { overview: null }),
        });
      }
    },
    async refresh(force = false) {
      const saved = refreshes.get(this);
      const at = Date.now();
      const day = beijingDay(at);
      const newDay = !!saved && saved.day !== day;
      if (force || newDay) invalidateReads();
      const current = {
        at,
        stamp: cacheStamp(),
        session: sessionStamp(),
        category: this.data.category,
        day,
      };
      refreshes.set(this, current);
      const newSession = saved?.session !== current.session;
      this.setData({
        signedIn: hasSession(),
        ...(newSession || saved?.category !== current.category
          ? { items: [], total: 0, hasContent: false, scrollTop: 0 }
          : {}),
        ...(newSession ? { overview: null } : {}),
        ...(newSession || newDay ? {
          daily: null, dailyItems: [], dailyReady: false,
          recentDaily: null, dailyOutdated: false,
        } : {}),
        loading: true,
        dailyLoading: true,
        pageLoading: false,
        error: "",
        dailyError: "",
        overviewError: "",
        authRequired: false,
        today: day,
      });
      const run = async (section: Section, load: () => Promise<void>) => {
        try {
          await load();
        } catch (error) {
          if (refreshes.get(this) !== current) return;
          if (section === "daily" && beijingDay() !== day) await this.refresh();
          else this.sectionFailure(section, error);
        }
      };
      const isCurrent = () =>
        refreshes.get(this) === current && current.session === sessionStamp();
      await Promise.all([
        run("latest", async () => {
          const list = await refreshList<Article>(
            "/reader/articles?" + query({ category: current.category }),
            this.data.items.length,
          );
          if (isCurrent())
            this.setData({
              items: list.items.map(card),
              total: list.total,
              loading: false,
              hasContent: true,
            });
        }),
        run("daily", async () => {
          const result = await readDaily(day);
          if (!isCurrent()) return;
          if (beijingDay() !== day) {
            await this.refresh();
            return;
          }
          this.setData({
            ...result,
            dailyItems: withReaderState(result.dailyItems, this.data.overview),
            dailyReady: true,
            dailyLoading: false,
          });
        }),
        run("overview", async () => {
          const overview = await request<Overview>("/reader/overview");
          if (isCurrent())
            this.setData({
              overview,
              dailyItems: withReaderState(this.data.dailyItems, overview),
            });
        }),
      ]);
    },
    async loadMore() {
      if (
        this.data.loading ||
        this.data.pageLoading ||
        this.data.items.length >= this.data.total
      )
        return;
      const started = refreshes.get(this);
      this.setData({ pageLoading: true, error: "" });
      try {
        const result = await request<List<Article>>(
          "/reader/articles?" +
            query({
              category: this.data.category,
              offset: this.data.items.length,
              limit: 20,
            }),
        );
        if (started !== refreshes.get(this)) return;
        this.setData({
          items: [...this.data.items, ...result.items.map(card)],
          total: result.total,
        });
      } catch (error) {
        if (started === refreshes.get(this))
          this.sectionFailure("latest", error);
      } finally {
        if (started === refreshes.get(this))
          this.setData({ pageLoading: false });
      }
    },
    onReachBottom() {
      if (this.data.mode === "latest") void this.loadMore();
    },
    async changeMode(event: Tap) {
      const mode = event.currentTarget.dataset.id;
      if (mode !== this.data.mode) this.setData({ mode });
      if (mode === "latest" || this.data.today !== beijingDay())
        await this.showCached();
    },
    async changeCategory(event: Tap) {
      const category = event.currentTarget.dataset.id;
      if (this.data.category === category) return;
      this.setData({ category });
      await this.refresh();
    },
    openReport,
  },
});
