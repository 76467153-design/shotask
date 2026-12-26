window.__ModuleLoader__.load({
  id: '@local/shotask-toggle',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const { useCallback, useEffect, useRef, useState } = React
    const API = '/shotask-api'
    let pluginCtx = null

    async function requestJson(path, options) {
      const response = await fetch(path, options)
      let payload = null
      try {
        payload = await response.json()
      } catch (_) {}
      if (!response.ok) {
        throw new Error(payload && payload.error ? payload.error : `HTTP ${response.status}`)
      }
      return payload || {}
    }

    async function postJson(path, payload) {
      return requestJson(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
    }

    function dataUrlToFile(pending) {
      const dataUrl = String(pending.dataUrl || '')
      const comma = dataUrl.indexOf(',')
      const head = comma < 0 ? '' : dataUrl.slice(0, comma)
      const match = /^data:(image\/[a-zA-Z0-9.+-]+);base64$/.exec(head)
      if (!match) throw new Error('截图数据格式不正确')
      const binary = atob(dataUrl.slice(comma + 1))
      const bytes = new Uint8Array(binary.length)
      for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
      const name = typeof pending.name === 'string' && pending.name
        ? pending.name
        : 'shotask-screenshot.png'
      return new File([bytes], name, { type: match[1] })
    }

    async function attachScreenshot(sessionId, pending) {
      if (!pluginCtx) throw new Error('DSH 插件还没准备好')
      const binding = pluginCtx.sessions.binding(sessionId)
      if (!binding || !binding.ctx) throw new Error('找不到当前对话')
      const file = dataUrlToFile(pending)
      const conversation = pluginCtx.conversation
      if (!conversation) throw new Error('对话服务不可用')

      let ordinary = true
      try {
        ordinary = binding.session.getSnapshot().subagent === null
      } catch (_) {}

      const drafts = conversation.createDrafts(sessionId, [file], ordinary)
      if (!drafts || drafts.length === 0) throw new Error('无法创建图片附件')
      const ids = drafts.map((draft) => draft.id)
      const input = conversation.input.for(binding.ctx)
      if (!input.addAttachments(ids)) {
        if (typeof conversation.releaseDraftAttachments === 'function') {
          conversation.releaseDraftAttachments(drafts)
        }
        throw new Error('输入框现在不能添加图片（可能正在发送中）')
      }
      try {
        input.focus()
      } catch (_) {}
    }

    function ShotAskToggle(props) {
      const sessionId = props && props.sessionId
      const [running, setRunning] = useState(false)
      const [loading, setLoading] = useState(true)
      const [busy, setBusy] = useState(false)
      const [hover, setHover] = useState(false)
      const [error, setError] = useState('')
      const busyRef = useRef(false)

      useEffect(() => {
        let cancelled = false
        async function refresh() {
          if (busyRef.current) return
          try {
            const data = await requestJson(API, { headers: { Accept: 'application/json' } })
            if (!cancelled) {
              setRunning(Boolean(data.running))
              setError('')
            }
          } catch (err) {
            if (!cancelled) setError(String(err && err.message ? err.message : err))
          } finally {
            if (!cancelled) setLoading(false)
          }
        }
        refresh()
        const timer = setInterval(refresh, 3000)
        return () => {
          cancelled = true
          clearInterval(timer)
        }
      }, [])

      useEffect(() => {
        if (!sessionId) return undefined
        let cancelled = false
        let timer = null

        async function tick() {
          if (cancelled) return
          try {
            const data = await requestJson(
              API + '/pending?sessionId=' + encodeURIComponent(sessionId),
              { headers: { Accept: 'application/json' } },
            )
            if (!cancelled && data && data.pending) {
              let attachmentFailure = null
              try {
                await attachScreenshot(sessionId, data.pending)
              } catch (err) {
                attachmentFailure = err
              }
              try {
                await postJson(API + '/pending/ack', { id: data.pending.id })
              } catch (_) {}
              const failureMessage = attachmentFailure
                ? String(
                  attachmentFailure && attachmentFailure.message
                    ? attachmentFailure.message
                    : attachmentFailure,
                )
                : ''
              try {
                await postJson(API + '/attach-result', {
                  ok: attachmentFailure === null,
                  error: failureMessage,
                })
              } catch (_) {}
              if (attachmentFailure) {
                if (!cancelled) setError(failureMessage)
                try {
                  const binding = pluginCtx.sessions.binding(sessionId)
                  if (binding && binding.ctx) {
                    pluginCtx.conversation.input.for(binding.ctx)
                      .notify('error', '截图发送到对话失败：' + failureMessage)
                  }
                } catch (_) {}
              } else if (!cancelled) {
                setError('')
              }
            }
          } catch (_) {
            // The plugin may be reloading; keep polling quietly.
          }
          if (!cancelled) timer = setTimeout(tick, 800)
        }

        async function start() {
          if (cancelled) return
          try {
            await postJson(API + '/context', { sessionId })
          } catch (_) {
            if (!cancelled) timer = setTimeout(start, 1000)
            return
          }
          if (!cancelled) await tick()
        }
        start()
        return () => {
          cancelled = true
          if (timer !== null) clearTimeout(timer)
        }
      }, [sessionId])

      const toggle = useCallback(async () => {
        if (busyRef.current) return
        busyRef.current = true
        setBusy(true)
        setError('')
        try {
          const data = await postJson(API, { action: running ? 'off' : 'on' })
          setRunning(Boolean(data.running))
          if (data.error) setError(String(data.error))
        } catch (err) {
          setError(String(err && err.message ? err.message : err))
        } finally {
          busyRef.current = false
          setBusy(false)
        }
      }, [running])

      const disabled = loading || busy
      const label = error ? '截图问问 · 出错' : '截图问问'
      const title = error
        ? `截图问问：${error}`
        : running
          ? '截图问问已开启，点击关闭'
          : '点击开启截图问问：截图后提取文字、总结图片或发送到当前对话'

      const buttonStyle = {
        display: 'inline-flex',
        alignItems: 'center',
        gap: '8px',
        flex: 'none',
        height: '28px',
        padding: '0 8px',
        border: 'none',
        borderRadius: '8px',
        background: hover && !disabled ? 'var(--dsw-alias-bg-layer-2)' : 'transparent',
        color: 'var(--dsw-alias-label-primary)',
        font: 'inherit',
        fontSize: '13px',
        lineHeight: 1,
        cursor: disabled ? 'default' : 'pointer',
        opacity: disabled ? 0.55 : 1,
      }
      const trackStyle = {
        position: 'relative',
        display: 'inline-block',
        flex: 'none',
        width: '32px',
        height: '18px',
        borderRadius: '999px',
        background: running
          ? 'var(--dsw-alias-brand-primary)'
          : 'var(--dsw-alias-border-l2)',
        transition: 'background-color 120ms ease',
      }
      const thumbStyle = {
        position: 'absolute',
        top: '2px',
        left: '2px',
        width: '14px',
        height: '14px',
        borderRadius: '999px',
        background: '#fff',
        boxShadow: '0 1px 2px rgba(0, 0, 0, 0.18)',
        transform: running ? 'translateX(14px)' : 'translateX(0)',
        transition: 'transform 120ms ease',
      }

      return h(
        'button',
        {
          type: 'button',
          role: 'switch',
          'aria-checked': running,
          'aria-label': '截图问问开关',
          'aria-busy': busy || loading,
          title,
          disabled,
          onClick: toggle,
          onMouseEnter: () => setHover(true),
          onMouseLeave: () => setHover(false),
          style: buttonStyle,
        },
        [
          h(
            'span',
            {
              key: 'label',
              style: {
                whiteSpace: 'nowrap',
                color: error ? 'var(--dsw-alias-state-error-primary)' : 'inherit',
              },
            },
            label,
          ),
          h('span', { key: 'track', style: trackStyle }, [
            h('span', { key: 'thumb', style: thumbStyle }),
          ]),
        ],
      )
    }

    return {
      inject: ['slots', 'sessions', 'conversation'],
      apply(ctx) {
        pluginCtx = ctx
        ctx.slots.inject('conversation.input.left', () =>
          ctx.slots.register(
            {
              name: 'conversation.input.left',
              id: 'shotask-toggle',
              order: 50,
            },
            ShotAskToggle,
          ),
        )
      },
    }
  },
})
