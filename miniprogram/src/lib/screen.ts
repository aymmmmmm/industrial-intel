/** 页面共用的加载、失败、缓存和翻页逻辑。 */
import {
  ApiError,
  CACHE_MS,
  cacheStamp,
  hasSession,
  invalidateReads,
  needsPasswordChange,
  query,
  refreshList,
  request,
  sessionStamp,
} from "./api";
import { resumeSession } from "./session";
import { List } from "./types";
import { toast } from "./view";

export const statusData = {
  loading: false,
  hasContent: false,
  error: "",
  gone: false,
  authRequired: false,
  scrollTop: 0,
};
export const listData = { items: [] as unknown[], total: 0, pageLoading: false };

export interface Screen {
  data: typeof statusData;
  setData(data: Record<string, unknown>): void;
}
interface ListScreen extends Screen {
  data: typeof statusData & typeof listData;
}
interface Run {
  epoch: number;
  scope: string;
  blank: object;
}
const runs = new WeakMap<object, Run>();
const snapshots = new WeakMap<object, { stamp: string; at: number }>();

function clear(page: Screen) {
  page.setData({ ...runs.get(page)?.blank, hasContent: false });
  snapshots.delete(page);
}

/** 开始一次加载。账号或查询范围变化时先清掉旧内容；blank 是页面内容为空时的数据。 */
export function begin(page: Screen, scope: string, blank: object) {
  const before = runs.get(page);
  const run = { epoch: sessionStamp(), scope, blank };
  runs.set(page, run);
  if (before?.epoch !== run.epoch || before.scope !== scope) {
    clear(page);
    page.setData({ scrollTop: 0 });
  }
  page.setData({ loading: true, error: "", gone: false, authRequired: false });
  return {
    /** 仍是最近一次加载，且账号没有变化。 */
    current: () => runs.get(page) === run && run.epoch === sessionStamp(),
    fail(error: unknown) {
      if (runs.get(page) === run) failure(page, error);
    },
  };
}
export function finish(page: Screen, data: Record<string, unknown>) {
  page.setData({ ...data, loading: false, hasContent: true });
  snapshots.set(page, { stamp: cacheStamp(), at: Date.now() });
}

export function failure(page: Screen, error: unknown) {
  const status = error instanceof ApiError ? error.status : -1;
  // 只有网络或服务器临时故障才保留上次的内容。
  if (status !== 0 && status < 500) clear(page);
  if (status === 428) wx.navigateTo({ url: "/pages/password/index" });
  page.setData({
    loading: false,
    error: error instanceof Error ? error.message : "加载失败，请重试",
    gone: status === 404,
    authRequired: status === 401 || status === 403,
  });
}
/** 按钮操作失败：登录失效时回到登录状态，其他情况只提示。 */
export function actionFailure(page: Screen, error: unknown) {
  if (error instanceof ApiError && [401, 403, 428].includes(error.status)) failure(page, error);
  else toast(error instanceof Error ? error.message : "操作未完成，请重试");
}

export function login() {
  wx.navigateTo({ url: "/pages/login/index" });
}
/** 个人操作前检查登录；未登录时打开登录页，不影响当前阅读。 */
export function signedIn() {
  if (needsPasswordChange()) wx.navigateTo({ url: "/pages/password/index" });
  else if (!hasSession()) login();
  else return true;
  return false;
}
/** 个人页面加载前检查登录；未登录时清空内容并显示登录入口。 */
export function checkLogin(page: Screen, blank: object) {
  const change = needsPasswordChange();
  if (hasSession() && !change) return true;
  begin(page, "", blank);
  clear(page);
  page.setData({ loading: false, authRequired: true, error: change ? "请先修改初始密码" : "" });
  if (change) wx.navigateTo({ url: "/pages/password/index" });
  return false;
}

/** 加载列表。返回时重新读取已加载的全部条数，保持阅读位置。 */
export async function loadList<T, V>(
  page: ListScreen,
  path: string,
  view: (item: T) => V,
  extras?: { blank: object; load(current: () => boolean): Promise<void> },
) {
  const run = begin(page, path, { ...listData, ...extras?.blank });
  try {
    const [list] = await Promise.all([
      refreshList<T>(path, page.data.items.length),
      extras?.load(run.current),
    ]);
    if (run.current()) finish(page, { items: list.items.map(view), total: list.total });
  } catch (error) {
    run.fail(error);
  }
}
export async function loadNext<T, V>(page: ListScreen, path: string, view: (item: T) => V) {
  const { items, total, pageLoading, loading } = page.data;
  if (loading || pageLoading || items.length >= total) return;
  const run = runs.get(page);
  const same = () => runs.get(page) === run;
  page.setData({ pageLoading: true });
  try {
    const next = await request<List<T>>(
      path + (path.includes("?") ? "&" : "?") + query({ offset: items.length, limit: 20 }),
    );
    if (same()) page.setData({ items: [...items, ...next.items.map(view)], total: next.total });
  } catch (error) {
    if (same()) actionFailure(page, error);
  } finally {
    if (same()) page.setData({ pageLoading: false });
  }
}

interface CachedScreen extends Screen {
  refresh(): Promise<void>;
  showCached(force?: boolean): Promise<void>;
}
export const screenMethods = {
  async onShow(this: CachedScreen) {
    await this.showCached();
  },
  async onPullDownRefresh(this: CachedScreen) {
    try {
      await this.showCached(true);
    } finally {
      wx.stopPullDownRefresh();
    }
  },
  async retry(this: CachedScreen) {
    await this.showCached(true);
  },
  async showCached(this: CachedScreen, force = false) {
    await resumeSession();
    if (this.data.loading) return;
    if (force) invalidateReads();
    const saved = snapshots.get(this);
    const fresh =
      !force && saved?.stamp === cacheStamp() && Date.now() - saved.at < CACHE_MS &&
      !needsPasswordChange() && !this.data.error && !this.data.authRequired;
    if (!fresh) await this.refresh();
    const { scrollTop } = this.data;
    wx.nextTick(() => wx.pageScrollTo({ scrollTop, duration: 0 }));
  },
  onPageScroll(this: Screen, event: { scrollTop: number }) {
    if (!this.data.loading) this.setData({ scrollTop: event.scrollTop });
  },
  browseToday() {
    wx.switchTab({ url: "/pages/today/index" });
  },
};
