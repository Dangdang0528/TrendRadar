import { useEffect, useState } from 'react'

import { ApiError, api } from '../api/client'
import type { Channel, ChannelType, DeliveryLog } from '../api/types'

const CHANNEL_LABEL: Record<ChannelType, string> = {
  feishu: '飞书',
  email: '邮箱',
  telegram: 'Telegram',
  webhook: 'Webhook',
}

const TRIGGER_LABEL: Record<string, string> = {
  schedule: '定时推送',
  test: '渠道测试',
  manual: '手动推送',
}

const STATUS_META: Record<string, { text: string; cls: string }> = {
  success: { text: '成功', cls: 'tag tag--ok' },
  failed: { text: '失败', cls: 'tag tag--danger' },
  skipped: { text: '已跳过', cls: 'tag tag--off' },
}

export default function Deliveries() {
  const [logs, setLogs] = useState<DeliveryLog[]>([])
  const [chans, setChans] = useState<Channel[]>([])
  const [limit, setLimit] = useState(50)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  async function load(n = limit) {
    setBusy(true)
    setErr('')
    try {
      const [rows, chs] = await Promise.all([api.deliveries(n), api.listChannels()])
      setLogs(rows)
      setChans(chs)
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

  function channelName(log: DeliveryLog): string {
    const ch = chans.find((c) => c.id === log.channel_id)
    const base = CHANNEL_LABEL[log.channel as ChannelType] ?? log.channel
    return ch?.label ? `${ch.label}(${base})` : base
  }

  const okCount = logs.filter((l) => l.status === 'success').length
  const failCount = logs.filter((l) => l.status === 'failed').length

  return (
    <>
      <div className="page-head">
        <h1>投递记录</h1>
        <p>每次投递(定时推送、手动推送、渠道测试)都会留痕,含失败原因。</p>
      </div>

      {err && <div className="alert alert--error">{err}</div>}

      <div className="card">
        <div className="row">
          <div className="row__main">
            <div className="row__title">
              最近 {logs.length} 条
              <span className="tag tag--ok">成功 {okCount}</span>
              <span className="tag tag--danger">失败 {failCount}</span>
            </div>
            <div className="row__sub">按投递时间倒序;失败与跳过均保留原因</div>
          </div>
          <div className="row__actions">
            <select
              value={limit}
              onChange={(e) => {
                const n = Number(e.target.value)
                setLimit(n)
                load(n)
              }}
              style={{ width: 110 }}
            >
              <option value={20}>最近 20 条</option>
              <option value={50}>最近 50 条</option>
              <option value={100}>最近 100 条</option>
            </select>
            <button className="btn btn--ghost btn--sm" onClick={() => load()} disabled={busy}>
              {busy ? '刷新中…' : '刷新'}
            </button>
          </div>
        </div>
      </div>

      <div className="card">
        {logs.length === 0 ? (
          <div className="empty">
            <strong>还没有投递记录</strong>
            去「投递渠道」页点一次「测试」,或手动触发一次推送,这里就会出现记录。
          </div>
        ) : (
          <div className="rows">
            {logs.map((log) => {
              const st = STATUS_META[log.status] ?? { text: log.status, cls: 'tag tag--off' }
              return (
                <div key={log.id} className="row">
                  <div className="row__main">
                    <div className="row__title">
                      {channelName(log)}
                      <span className={st.cls}>{st.text}</span>
                      <span className="tag tag--accent">
                        {TRIGGER_LABEL[log.trigger] ?? log.trigger}
                      </span>
                      {log.items > 0 && <span className="tag">{log.items} 条</span>}
                    </div>
                    <div className="row__sub">
                      {new Date(log.sent_at).toLocaleString()} · {log.report_date}
                      {log.detail ? ` · ${log.detail}` : ''}
                    </div>
                    {log.error && <div className="row__sub">{log.error}</div>}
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
