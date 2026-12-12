// 轻量 API 客户端:JWT 存 localStorage,fetch 封装 + 统一错误

import type {
  AIUsageSummary,
  Channel,
  ChannelTestResult,
  CrawlRunState,
  DeliveryLog,
  EventList,
  ExtractResult,
  GlobalFilterWords,
  HotlistOut,
  InboundNewsList,
  InboundTokenCreated,
  InboundTokenStatus,
  PlatformInfo,
  PlatformSelection,
  Schedule,
  Subscription,
  TokenResponse,
  UserPublic,
} from './types'

const BASE = '/api/v1'
const TOKEN_KEY = 'newsradar_token'

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}
export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token)
}
export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY)
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

function formatDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((d) => (typeof d === 'object' && d && 'msg' in d ? String((d as { msg: unknown }).msg) : String(d)))
      .join(';')
  }
  return detail ? JSON.stringify(detail) : '请求失败'
}

async function request<T>(
  path: string,
  opts: { method?: string; body?: unknown; auth?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = {}
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json'
  if (opts.auth !== false) {
    const t = getToken()
    if (t) headers['Authorization'] = `Bearer ${t}`
  }

  let res: Response
  try {
    res = await fetch(BASE + path, {
      method: opts.method ?? 'GET',
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    })
  } catch {
    // fetch 只在网络层失败时抛 TypeError(后端未启动/断网/被代理拦截)。
    // 这里必须包成 ApiError,否则调用方会退化成「创建失败」之类的泛化文案,
    // 让人误以为是参数或业务校验问题。
    throw new ApiError(0, '无法连接后端服务,请确认服务已启动(./run-dev.sh)')
  }

  if (res.status === 204) return undefined as T

  const text = await res.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      // 后端返回了非 JSON(常见于代理/网关拦截页,如 403/502 HTML)
      throw new ApiError(res.status, `服务返回了非预期响应 (${res.status}),请检查代理或网关配置`)
    }
  }
  if (!res.ok) {
    const msg =
      data && typeof data === 'object' && 'detail' in data
        ? formatDetail((data as { detail: unknown }).detail)
        : `请求失败 (${res.status})`
    throw new ApiError(res.status, msg)
  }
  return data as T
}

export const api = {
  // 认证
  register: (body: { email: string; password: string; nickname?: string }) =>
    request<{ user_id: number; email: string; verify_required: boolean }>('/auth/register', {
      method: 'POST',
      body,
      auth: false,
    }),
  login: (body: { email: string; password: string }) =>
    request<TokenResponse>('/auth/login', { method: 'POST', body, auth: false }),
  me: () => request<UserPublic>('/auth/me'),

  // 订阅
  platforms: () => request<{ platforms: PlatformInfo[]; source: string }>('/subscriptions/platforms'),
  putPlatforms: (platforms: string[]) =>
    request<PlatformSelection>('/subscriptions/platforms', { method: 'PUT', body: { platforms } }),
  getGlobalFilters: () => request<GlobalFilterWords>('/subscriptions/global-filters'),
  putGlobalFilters: (words: string[]) =>
    request<GlobalFilterWords>('/subscriptions/global-filters', { method: 'PUT', body: { words } }),
  listSubs: () => request<Subscription[]>('/subscriptions'),
  createSub: (body: { type: string; target: string; name?: string; config?: Record<string, unknown> }) =>
    request<Subscription>('/subscriptions', { method: 'POST', body }),
  updateSub: (id: number, body: { name?: string; config?: Record<string, unknown>; enabled?: boolean }) =>
    request<Subscription>(`/subscriptions/${id}`, { method: 'PATCH', body }),
  deleteSub: (id: number) => request<void>(`/subscriptions/${id}`, { method: 'DELETE' }),
  crawlNow: () => request<CrawlRunState>('/subscriptions/crawl', { method: 'POST' }),
  crawlStatus: () => request<CrawlRunState>('/subscriptions/crawl/status'),

  // 调度
  getSchedule: () => request<Schedule>('/schedule'),
  updateSchedule: (body: Partial<Schedule>) =>
    request<Schedule>('/schedule', { method: 'PUT', body }),
  aiUsage: () => request<AIUsageSummary>('/schedule/ai-usage'),

  // 渠道
  listChannels: () => request<Channel[]>('/channels'),
  createChannel: (body: {
    channel: string
    label?: string
    priority?: number
    credential: Record<string, unknown>
  }) => request<Channel>('/channels', { method: 'POST', body }),
  updateChannel: (
    id: number,
    body: { label?: string; credential?: Record<string, unknown>; priority?: number; enabled?: boolean },
  ) => request<Channel>(`/channels/${id}`, { method: 'PATCH', body }),
  deleteChannel: (id: number) => request<void>(`/channels/${id}`, { method: 'DELETE' }),
  testChannel: (id: number) => request<ChannelTestResult>(`/channels/${id}/test`, { method: 'POST' }),
  deliveries: (limit = 50) => request<DeliveryLog[]>(`/channels/deliveries?limit=${limit}`),

  // 事件聚合(最近一次抓取实时聚合,只读)
  events: (limit = 50, minSources = 1) =>
    request<EventList>(`/events?limit=${limit}&min_sources=${minSources}`),

  // 外部推送(扩信源)
  inboundNews: (limit = 20) => request<InboundNewsList>(`/ingest/news?limit=${limit}`),
  inboundToken: () => request<InboundTokenStatus>('/ingest/token'),
  createInboundToken: () =>
    request<InboundTokenCreated>('/ingest/token', { method: 'POST' }),
  revokeInboundToken: () => request<void>('/ingest/token', { method: 'DELETE' }),

  // 调试:正文试抓(仅后端 DEBUG 模式可用)
  hotlist: (date?: string, limit = 15) =>
    request<HotlistOut>(
      `/debug/hotlist?limit=${limit}` + (date ? `&date=${encodeURIComponent(date)}` : ''),
    ),
  extract: (urls: string[], force = false) =>
    request<ExtractResult>('/debug/extract', { method: 'POST', body: { urls, force } }),
}