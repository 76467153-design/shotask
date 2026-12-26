/**
 * Host half of the ShotAsk switch.
 *
 * The Client half talks to these local, same-origin endpoints:
 *   GET  /shotask-api                 -> { ok, running }
 *   POST /shotask-api {action}        -> { ok, running, error? }
 *   POST /shotask-api/context         -> remember the composer's current session
 *   POST /shotask-api/pending         -> queue a screenshot from ShotAsk
 *   GET  /shotask-api/pending?...     -> read it (only for the current session)
 *   POST /shotask-api/pending/ack     -> acknowledge it
 *
 * It starts/stops the existing ShotAsk Python helper (../shotask.py).
 */
import { spawn, spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const PLUGIN_DIR = path.dirname(fileURLToPath(import.meta.url))
const SHOTASK_DIR = path.resolve(PLUGIN_DIR, '..')
const SHOTASK_SCRIPT = path.join(SHOTASK_DIR, 'shotask.py')
const PYTHONW = path.join(SHOTASK_DIR, '.venv', 'Scripts', 'pythonw.exe')
const ROUTE_PATH = '/shotask-api'
const MAX_BODY_BYTES = 4096
const MAX_IMAGE_BYTES = 40 * 1024 * 1024

export const inject = ['webServer']

export function apply(ctx) {
  let child = null
  let lastError = ''
  let pendingScreenshot = null
  let pendingSeq = 0
  let activeSessionId = ''
  let lastAttachResult = null

  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

  function isAlive() {
    return child !== null && child.exitCode === null && child.signalCode === null
  }

  function appendError(chunk) {
    lastError = (lastError + String(chunk)).slice(-2000)
  }

  function stopHelper() {
    const current = child
    child = null
    if (current === null) return
    try {
      current.stdin?.end()
    } catch {}
    try {
      current.kill()
    } catch {}
    if (current.pid) {
      try {
        spawnSync('taskkill', ['/PID', String(current.pid), '/T', '/F'], {
          windowsHide: true,
          stdio: 'ignore',
        })
      } catch {}
    }
  }

  async function startHelper() {
    if (isAlive()) return { ok: true, running: true }
    child = null
    if (!existsSync(PYTHONW)) {
      return { ok: false, running: false, error: '找不到 .venv\\Scripts\\pythonw.exe。' }
    }
    if (!existsSync(SHOTASK_SCRIPT)) {
      return { ok: false, running: false, error: '找不到 shotask.py。' }
    }

    lastError = ''
    let spawned
    try {
      spawned = spawn(PYTHONW, [SHOTASK_SCRIPT], {
        cwd: SHOTASK_DIR,
        windowsHide: true,
        stdio: ['pipe', 'ignore', 'pipe'],
        env: {
          ...process.env,
          SHOTASK_PARENT_PIPE: '1',
          SHOTASK_DSH_ORIGIN: ctx.webServer.getOrigin().replace(/\/$/, ''),
        },
      })
    } catch (error) {
      return { ok: false, running: false, error: String(error?.message ?? error) }
    }
    child = spawned

    try {
      spawned.stdin?.on('error', () => {})
    } catch {}
    spawned.stderr?.setEncoding('utf8')
    spawned.stderr?.on('data', appendError)
    spawned.on('error', (error) => {
      appendError(error?.message ?? error)
      if (child === spawned) child = null
    })
    spawned.on('exit', (code, signal) => {
      if (child === spawned) child = null
      if (code !== null && code !== 0) appendError(`ShotAsk exited with code ${code}. `)
      if (signal && signal !== 'SIGTERM') appendError(`ShotAsk exited with signal ${signal}. `)
    })

    // Give the GUI/tray a moment to fail loudly before reporting success.
    await wait(600)
    if (child === spawned && spawned.exitCode === null) {
      return { ok: true, running: true }
    }
    return {
      ok: false,
      running: isAlive(),
      error: lastError.trim() || 'ShotAsk 没有成功启动。',
    }
  }

  function sendJson(res, statusCode, payload) {
    if (res.writableEnded) return
    const body = JSON.stringify(payload)
    res.statusCode = statusCode
    res.setHeader('Content-Type', 'application/json; charset=utf-8')
    res.setHeader('Cache-Control', 'no-store')
    res.setHeader('Content-Length', Buffer.byteLength(body))
    res.end(body)
  }

  function readBody(req, limit = MAX_BODY_BYTES) {
    return new Promise((resolve, reject) => {
      const chunks = []
      let size = 0
      req.on('data', (chunk) => {
        size += chunk.length
        if (size > limit) {
          reject(new Error('Request body is too large.'))
          return
        }
        chunks.push(chunk)
      })
      req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')))
      req.on('error', reject)
    })
  }

  ctx.effect(
    () =>
      ctx.webServer.register({
        kind: 'prefix',
        path: ROUTE_PATH,
        // Local control endpoint. State-changing POSTs still verify Origin below.
        auth: 'anonymous',
        handler: async (req, res) => {
          try {
            const url = new URL(req.url ?? '/', 'http://localhost')
            const pathname = url.pathname
            if (req.method === 'GET') {
              if (pathname === ROUTE_PATH) {
                sendJson(res, 200, {
                  ok: true,
                  running: isAlive(),
                  pending: pendingScreenshot !== null,
                  lastAttachResult,
                })
                return
              }
              if (pathname === ROUTE_PATH + '/pending') {
                const sessionId = url.searchParams.get('sessionId') ?? ''
                if (pendingScreenshot !== null && activeSessionId === sessionId) {
                  if (Date.now() - pendingScreenshot.createdAt > 120000) {
                    pendingScreenshot = null
                  }
                }
                const current = pendingScreenshot !== null && activeSessionId === sessionId
                  ? pendingScreenshot
                  : null
                sendJson(res, 200, {
                  ok: true,
                  pending: current === null
                    ? null
                    : { id: current.id, name: current.name, dataUrl: current.dataUrl },
                })
                return
              }
              sendJson(res, 404, { ok: false, error: 'Not found.' })
              return
            }
            if (req.method !== 'POST') {
              sendJson(res, 405, { ok: false, error: 'Method not allowed.' })
              return
            }

            const origin = typeof req.headers.origin === 'string'
              ? req.headers.origin.replace(/\/$/, '')
              : ''
            const allowedOrigin = ctx.webServer.getOrigin().replace(/\/$/, '')
            if (origin && origin !== allowedOrigin) {
              sendJson(res, 403, { ok: false, error: 'Origin not allowed.' })
              return
            }

            const contentType = String(req.headers['content-type'] ?? '')
              .split(';')[0]
              .trim()
              .toLowerCase()
            if (contentType !== 'application/json') {
              sendJson(res, 415, { ok: false, error: 'Content-Type must be application/json.' })
              return
            }

            let payload
            if (pathname === ROUTE_PATH + '/pending') {
              try {
                payload = JSON.parse(await readBody(req, MAX_IMAGE_BYTES))
              } catch (error) {
                sendJson(res, 400, { ok: false, error: `Bad request: ${error.message}` })
                return
              }
              if (
                typeof payload?.dataUrl !== 'string'
                || !/^data:image\/(?:png|jpeg);base64,/.test(payload.dataUrl)
              ) {
                sendJson(res, 400, { ok: false, error: 'dataUrl must be a PNG or JPEG data URL.' })
                return
              }
              if (activeSessionId === '') {
                sendJson(res, 409, {
                  ok: false,
                  error: '没有找到当前 DSH 对话。请先打开一个有「截图问问」开关的对话。',
                })
                return
              }
              const rawName = typeof payload.name === 'string' ? payload.name : ''
              const name = rawName.replace(/[^A-Za-z0-9._-]+/g, '_').slice(-80)
                || 'shotask-screenshot.png'
              pendingSeq += 1
              pendingScreenshot = {
                id: String(pendingSeq),
                name,
                dataUrl: payload.dataUrl,
                createdAt: Date.now(),
              }
              sendJson(res, 200, { ok: true, id: pendingScreenshot.id })
              return
            }

            try {
              payload = JSON.parse(await readBody(req))
            } catch (error) {
              sendJson(res, 400, { ok: false, error: `Bad request: ${error.message}` })
              return
            }

            if (pathname === ROUTE_PATH) {
              if (payload?.action === 'on') {
                sendJson(res, 200, await startHelper())
                return
              }
              if (payload?.action === 'off') {
                stopHelper()
                sendJson(res, 200, { ok: true, running: false })
                return
              }
              sendJson(res, 400, { ok: false, error: 'action must be "on" or "off".' })
              return
            }

            if (pathname === ROUTE_PATH + '/context') {
              const sessionId = typeof payload?.sessionId === 'string' ? payload.sessionId.trim() : ''
              if (sessionId === '') {
                sendJson(res, 400, { ok: false, error: 'sessionId is required.' })
                return
              }
              activeSessionId = sessionId
              sendJson(res, 200, { ok: true })
              return
            }

            if (pathname === ROUTE_PATH + '/pending/ack') {
              if (pendingScreenshot !== null && payload?.id === pendingScreenshot.id) {
                pendingScreenshot = null
              }
              sendJson(res, 200, { ok: true })
              return
            }

            if (pathname === ROUTE_PATH + '/attach-result') {
              lastAttachResult = {
                ok: payload?.ok === true,
                error: typeof payload?.error === 'string' ? payload.error : '',
                at: Date.now(),
              }
              sendJson(res, 200, { ok: true })
              return
            }

            sendJson(res, 404, { ok: false, error: 'Not found.' })
          } catch (error) {
            sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
          }
        },
      }),
    'shotask: register control route',
  )

  ctx.effect(() => () => stopHelper(), 'shotask: stop helper when plugin unloads')
}
