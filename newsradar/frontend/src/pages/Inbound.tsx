import { useEffect, useState } from 'react'

import { ApiError, api } from '../api/client'
import type { InboundNewsItem, InboundTokenStatus } from '../api/types'

const STATUS_META: Record<string, { text: string; cls: string }> = {
  pending: { text: '待推送', cls: 'tag tag--accent' },
  consumed: { text: '已加入推送', cls: 'tag tag--ok' },
}

export default function Inbound() {
  const [token, setToken] = useState<InboundTokenStatus | null>(null)
  const [freshToken, setFreshToken] = useState('')
  const [items, setItems] = useState<InboundNewsItem[]>([])
  const [err, setErr] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  async function load() {
    setErr('')
    try {
      const [status, news] = await Promise.all([api.inboundToken(), api.inboundNews(20)])
      setToken(status)
      setItems(news.items)
    } catch (ex) {
      setErr(ex instanceof ApiError ? ex.message : '加载失败')
    }
  }

  useEffect(() => {
    load()
  }, [])

  async function createToken() {
    if (token?.enabled && !window.confirm('重新生成后旧令牌立即失效,外部系统需要同步更新。继续?')) {
      return
    }
    setBusy(true)
    setErr('')
    setNotice('')
    try {
      const created = await api.createInboundToken()
      setFreshToken(created.token)
      setToken({ enabled: true, prefix: created.prefix, created_at: created.created_at })
      setNotice('令牌已生成。明文只显示这一次,请立即复制保存。')
    } catch (ex) {
      setErr(ex instanceof ApiError ? ex.message : '生成失败')
    } finally {
      setBusy(false)
    }
  }

  async function revokeToken() {
    if (!window.confirm('撤销后外部系统将无法推送(返回 401),确定?')) return
    setBusy(true)
    setErr('')
    setNotice('')
    try {
      await api.revokeInboundToken()
      setFreshToken('')
      setToken({ enabled: false, prefix: null, created_at: null })
      setNotice('令牌已撤销')
    } catch (ex) {
      setErr(ex instanceof ApiError ? ex.message : '撤销失败')
    } finally {
      setBusy(false)
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text)
      setNotice('已复制到剪贴板')
    } catch {
      setNotice('复制失败,请手动选中复制')
    }
  }

  const endpoint = `${window.location.origin}/api/v1/ingest/news`
  const shownToken = freshToken || '你的推送令牌'
  const curl = `curl -X POST ${endpoint} \\
  -H "X-Ingest-Token: ${shownToken}" \\
  -H "Content-Type: application/json" \\
  -d '{"items":[{"title":"新闻标题","url":"https://example.com/a","source":"我的爬虫"}]}'`

  return (
    <>
      <div className="page-head">
        <h1>外部推送</h1>
        <p>把内置平台/RSS 覆盖不到的信源(自建爬虫、自动化工具)推送进来,参与事件聚合与定时推送。</p>
      </div>

      {err && <div className="alert alert--error">{err}</div>}
      {notice && <div className="alert alert--ok">{notice}</div>}

      <div className="card">
        <h3 className="card__title">推送令牌</h3>
        <p className="card__hint">
          外部系统通过请求头 <code>X-Ingest-Token</code> 鉴权;令牌只保存摘要,明文仅生成时显示一次。
        </p>
        <div className="row">
          <div className="row__main">
            <div className="row__title">
              {token?.enabled ? (
                <>
                  <span className="tag tag--ok">已启用</span>
                  <code>{token.prefix}…</code>
                </>
              ) : (
                <span className="tag tag--off">未启用</span>
              )}
            </div>
            <div className="row__sub">
              {token?.enabled && token.created_at
                ? `生成于 ${new Date(token.created_at).toLocaleString()}`
                : '生成令牌后才能接收外部推送'}
            </div>
          </div>
          <div className="row__actions">
            <button className="btn btn--primary btn--sm" onClick={createToken} disabled={busy}>
              {token?.enabled ? '重新生成' : '生成令牌'}
            </button>
            {token?.enabled && (
              <button className="btn btn--ghost btn--sm" onClick={revokeToken} disabled={busy}>
                撤销
              </button>
            )}
          </div>
        </div>

        {freshToken && (
          <div style={{ marginTop: 12 }}>
            <div className="row__sub">新令牌(仅显示一次):</div>
            <div className="actions" style={{ alignItems: 'center' }}>
              <code style={{ wordBreak: 'break-all' }}>{freshToken}</code>
              <button className="btn btn--ghost btn--sm" onClick={() => copy(freshToken)}>
                复制
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="card">
        <h3 className="card__title">调用方式</h3>
        <p className="card__hint">
          单次最多 50 条;相同标题+链接重复推送会被忽略。条目先进入「待推送」,下次抓取/定时推送时并入「外部推送」分组。
        </p>
        <pre
          style={{
            background: 'rgba(0,0,0,0.25)',
            padding: 12,
            borderRadius: 8,
            overflowX: 'auto',
            fontSize: 12,
            lineHeight: 1.6,
          }}
        >
          {curl}
        </pre>
        <div className="actions">
          <button className="btn btn--ghost btn--sm" onClick={() => copy(curl)}>
            复制示例
          </button>
        </div>
      </div>

      <div className="card">
        <div className="row">
          <div className="row__main">
            <div className="row__title">最近推送</div>
            <div className="row__sub">待推送=还没并入下一次报告;已加入推送=已被某次流水线消费</div>
          </div>
          <div className="row__actions">
            <button className="btn btn--ghost btn--sm" onClick={load}>
              刷新
            </button>
          </div>
        </div>
        {items.length === 0 ? (
          <div className="empty">
            <strong>还没有外部推送</strong>
            生成令牌后,用上面的 curl 示例推一条试试。
          </div>
        ) : (
          <div className="rows">
            {items.map((item) => {
              const st = STATUS_META[item.status] ?? { text: item.status, cls: 'tag' }
              return (
                <div key={item.id} className="row">
                  <div className="row__main">
                    <div className="row__title">
                      {item.url ? (
                        <a href={item.url} target="_blank" rel="noreferrer">
                          {item.title}
                        </a>
                      ) : (
                        item.title
                      )}
                      <span className={st.cls}>{st.text}</span>
                      {item.source && <span className="tag">{item.source}</span>}
                    </div>
                    <div className="row__sub">
                      {item.created_at ? new Date(item.created_at).toLocaleString() : ''}
                      {item.summary ? ` · ${item.summary.slice(0, 60)}` : ''}
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>
    </>
  )
}
