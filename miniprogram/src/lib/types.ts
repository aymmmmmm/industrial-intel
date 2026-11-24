import type { Diagram, layoutDiagram } from "./diagram";
export type Category =
  | "analytics"
  | "platform"
  | "timeseries"
  | "phm"
  | "agent"
  | "application";
export interface Evidence {
  id: string;
  source_title: string;
  url: string;
  source_date: string | null;
  locator: string;
  quote: string;
  claim: string;
  conditions: string;
  nature: string;
}
export interface Block {
  type: "paragraph" | "list" | "table";
  text: string;
  items: string[];
  headers: string[];
  rows: string[][];
  evidence_ids: string[];
  refs?: Evidence[];
}
export interface Section {
  diagram?: Diagram | null;
  diagramView?: ReturnType<typeof layoutDiagram>;
  diagramRefs?: Evidence[];
  lead: string;
  blocks: Block[];
}
export interface Content {
  title: string;
  category: Category;
  publisher: string;
  source_date: string | null;
  basis: string;
  summary: { reading: string; insight: string };
  reading: Section;
  insight: Section;
}
export interface ImageReference {
  preview_kind?: "raster" | "svg";
  preview_url?: string;
  source_qr_url?: string;
  caption: string;
  source_url: string;
}
export interface ArticleImage extends ImageReference {
  url: string;
  attribution?: string;
  license?: string;
}
export interface Article {
  images?: ArticleImage[];
  image_references?: ImageReference[];
  diagram_preview?: { from: string; to: string; label: string } | null;
  id: string;
  version: number;
  content: Content;
  sources: Evidence[];
  first_published_at: string;
  readStateKnown?: boolean;
  read_at?: string | null;
  favorite?: boolean;
  categoryName?: string;
  displayDate?: string;
  publishedDate?: string;
}
export interface Topic {
  id: string;
  name: string;
  facet: string;
  count: number;
  followed: boolean;
}
export interface Overview {
  article_states?: Record<
    string,
    { read_at: string | null; favorite: boolean }
  >;
  total: number;
  unread: number;
  favorites: number;
  follows: number;
  history: number;
  categories: Record<string, number>;
}
export interface Theme {
  title: string;
  article_ids: string[];
  reading: Section;
  insight: Section;
  articles?: Article[];
}
export interface Report {
  id: string;
  kind: string;
  window_start: string;
  window_end: string;
  version: number;
  content: { title: string; lead: string; themes: Theme[] };
  sources: Article[];
  period?: string;
}
export interface ReportCard {
  id: string;
  title: string;
  lead: string;
  window_start: string;
  window_end: string;
  theme_count: number;
  article_count: number;
  period?: string;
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
  role: string;
}
export interface Preferences {
  daily: boolean;
  major: boolean;
  weekly: boolean;
  channel_status: string;
}
export type Tap = WechatMiniprogram.TouchEvent;
