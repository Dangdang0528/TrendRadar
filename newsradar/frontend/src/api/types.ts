// 与后端 Pydantic schema 对齐的类型定义

export interface UserPublic {
  id: number
  email: string
  nickname: string | null
  timezone: string
  language: string
  email_verified: boolean
  is_active: boolean
  created_at: string | null
}

export interface TokenResponse {
  access_token: string
  token_type: string
  user_id: number
  expires_in: number
}

export type SubType = 'platform' | 'rss' | 'keyword' | 'ai_interest' | 'global_filter'

/** 一个关键词词组,对应 frequency_words.txt 里由空行分隔的一个块 */
export interface KeywordGroupConfig {
  alias: string | null
  words: string[]
  required: string[]
  filters: string[]
  max_count: number
}

export interface Subscription {
  id: number
  user_id: number
  type: SubType
  target: string
  name: string | null
  config: Record<string, unknown>
  enabled: boolean
  created_at: string | null
}

export interface PlatformInfo {
  id: string
  name: string
  enabled: boolean
  /** 该平台最近一次抓到数据的时间;从未抓到为 null */
  last_updated: string | null
}

/** 平台多选结果;空列表表示"不限制",即抓取全部平台 */
export interface PlatformSelection {
  platforms: string[]
}

/** 全局过滤词,命中即排除整条新闻 */
export interface GlobalFilterWords {
  words: string[]
}

/** 一次手动抓取的结果摘要 */
export interface CrawlRunResult {
  ok: boolean
  platforms: string[]
  failed: string[]
  fetched: number
  hotlist: number
  rss: number
  elapsed_sec: number
}

/** 手动抓取状态(前端轮询) */
export interface CrawlRunState {
  running: boolean
  started_at: string | null
  finished_at: string | null
  result: CrawlRunResult | null
  error: string | null
}

export type ReportMode = 'daily' | 'current' | 'incremental'

export interface Schedule {
  cron_expr: string
  report_mode: ReportMode
  enable_ai_summary: boolean
  ai_language: string
  ai_max_news: number
  channel_filter: Record<string, unknown> | null
  enabled: boolean
  user_id: number
  next_run_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface AIUsageSummary {
  today_count: number
  today_cost_cents: number
  month_count: number
  month_cost_cents: number
}

export type ChannelType = 'feishu' | 'email' | 'telegram' | 'webhook'

export interface Channel {
  id: number
  user_id: number
  channel: ChannelType
  label: string | null
  priority: number
  enabled: boolean
  created_at: string | null
}

export interface ChannelTestResult {
  success: boolean
  message: string
  channel: string
  sent_at: string
  items: number
  report_type: string | null
}

export type DeliveryTrigger = 'schedule' | 'test' | 'manual'
export type DeliveryStatus = 'success' | 'failed' | 'skipped'

/** 一次投递记录 */
export interface DeliveryLog {
  id: number
  channel: string
  channel_id: number | null
  trigger: DeliveryTrigger
  report_date: string
  status: DeliveryStatus
  items: number
  detail: string | null
  error: string | null
  sent_at: string
}

/** 事件下的一篇报道 */
export interface EventMember {
  title: string
  url: string
  source_name: string
}

/** 聚合后的一条事件(同一事件的多篇报道合成一条) */
export interface NewsEventItem {
  event_id: string
  title: string
  url: string
  source_name: string
  sources: string[]
  source_count: number
  heat: number
  first_time: string | null
  last_time: string | null
  group: string
  kind: 'hotlist' | 'rss' | 'inbound'
  members: EventMember[]
}

export interface EventList {
  total_titles: number
  total_events: number
  merged_events: number
  events: NewsEventItem[]
}

/** 调试:热榜条目(供试抓正文选源) */
export interface HotlistItem {
  title: string
  url: string
  source: string
}

export interface HotlistOut {
  date: string
  dates: string[]
  items: HotlistItem[]
}

/** 调试:单个链接的正文试抓结果 */
export interface ExtractItem {
  url: string
  ok: boolean
  from_cache: boolean
  length: number
  content: string
}

export interface ExtractResult {
  total: number
  ok_count: number
  results: ExtractItem[]
}

/** 外部推送:令牌状态(不返回明文) */
export interface InboundTokenStatus {
  enabled: boolean
  prefix: string | null
  created_at: string | null
}

/** 新建/轮换令牌:明文仅本次返回 */
export interface InboundTokenCreated {
  token: string
  prefix: string
  created_at: string
}

/** 外部推送:已入库的条目 */
export interface InboundNewsItem {
  id: number
  source: string
  title: string
  url: string
  summary: string | null
  status: 'pending' | 'consumed'
  published_at: string | null
  consumed_at: string | null
  created_at: string | null
}

export interface InboundNewsList {
  total: number
  items: InboundNewsItem[]
}