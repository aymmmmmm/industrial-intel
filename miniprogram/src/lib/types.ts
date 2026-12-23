import type { Diagram, layoutDiagram } from "./diagram";
export interface Evidence {
  id: string;
  source_title: string;
  url: string;
  source_date: string | null;
  locator: string;
  quote: string;
  conditions: string;
}
export interface Block {
  type: "paragraph" | "list" | "table";
  text: string;
  items: string[];
  headers: string[];
  rows: string[][];
  evidence_ids: string[];
}
export interface Section {
  diagram?: Diagram | null;
  lead: string;
  blocks: Block[];
}
export interface ImageReference {
  preview_kind?: "raster" | "svg";
  preview_url?: string;
  source_qr_url?: string;
  caption: string;
  source_url: string;
}
export interface ArticleImage {
  url: string;
  caption: string;
  source_url: string;
  attribution?: string;
  license?: string;
}
/** 列表接口只返回标题、来源和摘要；正文字段只在文章详情和汇总中出现。 */
export interface ArticleCard {
  id: string;
  first_published_at: string;
  read_at?: string | null;
  favorite?: boolean;
  content: {
    title: string;
    category: string;
    publisher: string;
    source_date: string | null;
    summary: { reading: string; insight: string };
  };
}
export interface Article extends ArticleCard {
  content: ArticleCard["content"] & {
    basis: string;
    reading: Section;
    insight: Section;
  };
  sources: Evidence[];
  images?: ArticleImage[];
  image_references?: ImageReference[];
}
export interface Report {
  id: string;
  kind: "daily" | "weekly";
  window_start: string;
  window_end: string;
  content: {
    title: string;
    themes: Array<{
      title: string;
      article_ids: string[];
      reading: Section;
      insight: Section;
    }>;
  };
  sources: Article[];
}
export interface ReportCard {
  id: string;
  title: string;
  window_start: string;
  window_end: string;
  theme_count: number;
  article_count: number;
  first_published_at?: string;
  first_theme?: string | null;
}
export interface Overview {
  total: number;
  favorites: number;
  history: number;
  categories: Record<string, number>;
  next_daily_at?: string | null;
}
export interface Topic {
  name: string;
  facet: string;
  count: number;
}
export interface List<T> {
  items: T[];
  total: number;
}
export interface Member {
  must_change_password?: boolean;
  id: string;
  display_name: string;
  username: string;
}
export type NoticeKind = "daily" | "weekly" | "major";
export type Preferences = Record<NoticeKind, boolean>;
export interface Channel {
  configured: boolean;
  sending_enabled: boolean;
  bound: boolean;
  templates: Partial<Record<NoticeKind, string>>;
  grants: Partial<Record<NoticeKind, number>> | null;
}
export type DiagramView = { title: string; caption: string; alt: string; layout: ReturnType<typeof layoutDiagram> };
export type Tap = WechatMiniprogram.TouchEvent;
