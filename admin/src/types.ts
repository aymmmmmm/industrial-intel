import type { Diagram } from "../../miniprogram/src/lib/diagram";
export type { Diagram } from "../../miniprogram/src/lib/diagram";
export type Member = {
  id: string;
  username: string;
  display_name: string;
  role: string;
  active: boolean;
};
export type Session = { member: Member; csrf_token: string };
export type ImportTask = {
  id: string;
  url: string;
  status: string;
  attempts: number;
  version_id: string | null;
  error: string | null;
  created_at: string;
};
export type SourceBlock = {
  id: string;
  kind: string;
  text: string;
  locator: string;
  rows?: string[][];
};
export type SourceDocument = {
  id: string;
  title: string;
  final_url: string;
  published_date: string | null;
  blocks: SourceBlock[];
  warnings: string[];
  content_hash: string;
};
export type Evidence = {
  id: string;
  claim: string;
  quote: string;
  conditions: string;
  nature: string;
  locator: string;
  source_title: string;
  url: string;
  document_version_id: string;
  block_id: string;
};
export type Block = {
  type: "paragraph" | "list" | "table";
  text: string;
  items: string[];
  headers: string[];
  rows: string[][];
  evidence_ids: string[];
};
export type Section = {
  lead: string;
  blocks: Block[];
  diagram?: Diagram | null;
};
export type Content = {
  title: string;
  category: string;
  publisher: string;
  source_date: string | null;
  basis: string;
  summary: { reading: string; insight: string };
  reading: Section;
  insight: Section;
};
export type Article = {
  id: string;
  revision: number;
  version: number;
  status: string;
  published_version: number | null;
  content: Content;
  sources: Evidence[];
  event_key?: string;
};
export type Page<T> = { items: T[]; total: number };
export type Checks = { errors: string[]; warnings: string[] };
export type Overview = {
  imports: Record<string, number>;
  articles: Record<string, number>;
  documents: number;
  evidence: number;
  generation: {
    provider: string;
    provider_label: string;
    available: boolean;
    reason: string;
  };
};

export const categories: Record<string, string> = {
  analytics: "工业分析软件",
  platform: "工业数据平台",
  timeseries: "时序数据分析",
  phm: "振动分析与 PHM",
  agent: "工业智能体与工作流",
  application: "相关生产应用",
};
export const statusNames: Record<string, string> = {
  queued: "等待处理",
  processing: "正在解析",
  succeeded: "解析完成",
  failed: "处理失败",
  draft: "待审核草稿",
  published: "已发布",
  withdrawn: "已撤回",
};
export const natures: Record<string, string> = {
  vendor: "厂商自述",
  paper: "期刊论文",
  preprint: "预印本",
  abstract: "仅依据摘要",
  independent: "独立资料",
};
export const blankBlock = (): Block => ({
  type: "paragraph",
  text: "",
  items: [],
  headers: [],
  rows: [],
  evidence_ids: [],
});
export const blankContent = (): Content => ({
  title: "",
  category: "platform",
  publisher: "",
  source_date: null,
  basis: "",
  summary: { reading: "", insight: "" },
  reading: { lead: "", blocks: [blankBlock()] },
  insight: { lead: "", blocks: [blankBlock()] },
});
