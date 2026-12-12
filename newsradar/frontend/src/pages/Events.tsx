import { useEffect, useState } from 'react'

import { ApiError, api } from '../api/client'
import type { EventList, NewsEventItem } from '../api/types'

const KIND_LABEL: Record<string, string> = {
  hotlist: '热榜',
  rss: 'RSS',
  inbound: '外部',
}

function formatTime(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString()
}

export default function Events() {
  const [data, setData] = useState<EventList | null>(null)
  const [minSources, setMinSources] = useState(1)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  async function load(min = minSources) {
    setBusy(true)
    setErr('')
    try {
      setData(await api.events(100, min))
    } catch (ex) {
      setErr(ex instanceof ApiError ? ex.message : '加载失败')
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const events = data?.events ?? []

  return (
    <>
      <div className="page-head">
        <h1>事件聚合</h1>
        <p>同一事件被多个平台收录时只保留一条,热度 = 独立来源数按 24 小时半衰期衰减。</p>
      </div>

      {err && <div className="alert alert--error">{err}</div>}

      <div className="stat-row">
        <div className="stat">
          <div className="stat__label">原始条目</div>
          <div className="stat__value">
            {data?.total_titles ?? 0}
            <span className="stat__unit">条</span>
          </div>
        </div>
        <div className="stat">
          <div className="stat__label">聚合后事件</div>
          <div className="stat__value">
            {data?.total_events ?? 0}
            <span className="stat__unit">个</span>
          </div>
        </div>
        <div className="stat">
          <div className="stat__label">多来源事件</div>
          <div className="stat__value">
            {data?.merged_events ?? 0}
            <span className="stat__unit">个</span>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="row">
          <div className="row__main">
            <div className="row__title">最近一次抓取的聚合结果</div>
            <div className="row__sub">
              基于当前订阅关键词实时计算,不落库;时间窗 48 小时,相似标题合并为同一事件
            </div>
          </div>
          <div className="row__actions">
            <select
              value={minSources}
              onChange={(e) => {
                const n = Number(e.target.value)
                setMinSources(n)
                load(n)
              }}
              style={{ width: 150 }}
            >
              <option value={1}>全部事件</option>
              <option value={2}>只看多来源</option>
              <option value={3}>仅 3 家以上</option>
            </select>
            <button className="btn btn--ghost btn--sm" onClick={() => load()} disabled={busy}>
              {busy ? '刷新中…' : '刷新'}
            </button>
          </div>
        </div>
      </div>

      <div className="card">
        {events.length === 0 ? (
          <div className="empty">
            <strong>还没有可聚合的数据</strong>
            先去「订阅」页点一次「立即抓取」,再回到这里查看同一事件被合并后的结果。
          </div>
        ) : (
          <div className="rows">
            {events.map((ev) => (
              <EventRow key={`${ev.kind}-${ev.event_id}`} event={ev} />
            ))}
          </div>
        )}
      </div>
    </>
  )
}

function EventRow({ event }: { event: NewsEventItem }) {
  return (
    <div className="row">
      <div className="row__main">
        <div className="row__title">
          {event.url ? (
            <a href={event.url} target="_blank" rel="noreferrer">
              {event.title}
            </a>
          ) : (
            event.title
          )}
          {event.source_count > 1 && (
            <span className="tag tag--accent">{event.source_count} 家媒体</span>
          )}
          <span className="tag">热度 {event.heat.toFixed(2)}</span>
          <span className="tag tag--off">{KIND_LABEL[event.kind] ?? event.kind}</span>
          {event.group && <span className="tag">{event.group}</span>}
        </div>
        <div className="row__sub">
          {event.sources.join(' · ')}
          {event.last_time ? ` · ${formatTime(event.last_time)}` : ''}
          {event.source_count > 1 ? ` · 合并 ${event.members.length} 篇报道` : ''}
        </div>
        {event.members.length > 1 && (
          <details style={{ marginTop: 6 }}>
            <summary className="row__sub" style={{ cursor: 'pointer' }}>
              查看 {event.members.length} 篇报道
            </summary>
            <div style={{ marginTop: 6 }}>
              {event.members.map((m, idx) => (
                <div key={`${m.title}-${idx}`} className="row__sub">
                  [{m.source_name || '未知来源'}] {m.url ? (
                    <a href={m.url} target="_blank" rel="noreferrer">
                      {m.title}
                    </a>
                  ) : (
                    m.title
                  )}
                </div>
              ))}
            </div>
          </details>
        )}
      </div>
    </div>
  )
}
